"""P2/P3 のための軽量な DNS 問い合わせ。

**本格計測は P4** である。ここは候補展開と一次実証のための最小限で、
バックエンドのプラガブル化やクロスチェックは P4 の責務。

守っていること
  - 原則5: `observed`（クエリ自体が成功したか）と
    `record_present`（レコードが存在したか）を必ず分ける
  - NXDOMAIN と NODATA はリトライしない。一時的失敗ではなく確定結果だから
  - 同じ名前を二度引かない（キャッシュ）。大手プロバイダの権威DNSに
    不当な負荷をかけないための倫理的義務でもある
  - レート制御。既定は控えめにしてある
"""

from __future__ import annotations

import random
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Protocol

import dns.exception
import dns.flags
import dns.message
import dns.query
import dns.rcode
import dns.rdatatype
import dns.resolver
import dns.rrset


@dataclass
class DnsAnswer:
    """1回の問い合わせの結果。原則5をそのまま型にしたもの。"""

    name: str
    rtype: str
    #: クエリ自体が成功したか。False は「取れなかった」
    observed: bool
    #: レコードが存在したか。observed=False のときは None（不明）
    record_present: bool | None
    rcode: str
    values: list[str] = field(default_factory=list)
    #: TXT は character-string の配列のまま持つ。連結は呼び出し側の判断
    txt_strings: list[list[str]] = field(default_factory=list)
    error: str | None = None
    duration_ms: int | None = None
    #: DNSSEC の AD フラグ。上流リゾルバが検証済みと示したか。
    #: DO を立てて引いた場合のみ意味を持つ。取れなければ None
    authenticated_data: bool | None = None
    #: 応答が truncated だったため TCP に切り替えたか
    used_tcp: bool = False
    #: 辿った CNAME の先。DKIM セレクタの委譲先を知るために保存する。
    #: `selector._domainkey.example.com CNAME selector.example.dkim.amazonses.com`
    #: のような委譲は **最も強い推定証拠** になる（DESIGN.md P6 二段推定）。
    #: 値だけ見ていると委譲先が分からず、P6 の DKIM_CNAME 照合ができない
    cname_chain: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return not self.observed


class Resolver(Protocol):
    def query(self, name: str, rtype: str) -> DnsAnswer: ...


#: リトライしない rcode。確定結果であって一時的失敗ではない。
#: DKIMセレクタ探索では NODATA が正常系の大半を占めるため、
#: ここを間違えるとクエリ量が数倍に膨らむ。
TERMINAL_RCODES = {"NOERROR", "NXDOMAIN", "NODATA"}


#: 残す見本の数。全部残すと manifest が膨らむ
ERROR_SAMPLES = 5

#: 1本の UDP ソケットで投げる問い合わせの数。**1本ごとに開き直さない。**
#:
#: 2026-10-31 の米国計測（run 41188787298 / 41211984604）で、P4 の問い合わせの
#: 34〜47% が時間切れになり、投げ直すとほぼ必ず返った。TCP への切り替えは
#: 一度も失敗していない。dnspython は既定で1本ごとに新しいソケット（新しい
#: 送信元ポート）を開くので、24本並行・数時間で同じ宛先（公開リゾルバの
#: 53番）への UDP の流れが十万を超える。ランナーの外側の NAT は UDP の流れを
#: 数分覚えているので、対応表があふれると落ちる、という見立てである。
#:
#: スレッドごとに1本を使い回し、この本数ごとに開き直す（送信元ポートを
#: 固定し続けない。偽の応答を当てられにくくするため）。遅れて届いた前の
#: 問い合わせへの応答は ID が合わないので読み捨てる（ignore_errors）
UDP_SOCKET_REUSE = 100


class DnsResolver:
    """dnspython による実装。キャッシュとレート制御つき。

    ## 複数スレッドから呼んでよい

    P4 は1ドメインあたり約58本引く。**往復が直列に積み上がる**ので、
    2026-09 の国内計測では1ドメイン 7.7秒・実効 7.5 qps しか出ず、
    2,153ドメインで4時間36分かかってジョブの上限に当たった
    （設定の `qps: 80` は一度も効いていない ── 上流への往復が律速）。

    そこで応答待ちだけを重ねられるようにした。**投げる間隔は全スレッドで
    共有する**ので、権威DNSから見た単位時間あたりの本数は直列のときと
    変わらない。ctlog.py と同じ考え方である。

    守るものが3つあり、**どれか1つでも外すと壊れ方が違う。**

      間隔    共有しないと実効 qps が本数倍になる（絞りを外したことになる）
      キャッシュ  同時に触ると取りこぼす。同じ名前を二度引くのは相手に失礼
      統計    加算が競合すると、原則4（件数を必ず記録する）の数字が狂う
    """

    def __init__(
        self,
        nameservers: list[str] | None = None,
        *,
        timeout: float = 5.0,
        tcp_timeout: float | None = None,
        retries: int = 2,
        backoff: tuple[float, ...] = (1.0, 3.0),
        qps: float = 20.0,
        cache: bool = True,
        want_dnssec: bool = True,
    ) -> None:
        system = dns.resolver.Resolver(configure=True)
        self.nameservers = [str(n) for n in (nameservers or system.nameservers)]
        self.timeout = timeout
        #: TCP は UDP が truncated だったときだけ使う。詰まりやすいので別に持つ
        self.tcp_timeout = tcp_timeout if tcp_timeout is not None else timeout
        self.retries = retries
        self.backoff = backoff
        self.min_interval = 1.0 / qps if qps > 0 else 0.0
        #: DO を立てて引く。DNSSEC の観測は他のクエリに相乗りできる
        self.want_dnssec = want_dnssec
        self._cache: dict[tuple[str, str], DnsAnswer] | None = {} if cache else None
        self._last_call = 0.0
        # **投げる間隔は全スレッドで1つ。** スレッドごとに持つと、本数ぶんだけ
        # 実効 qps が上がる ── 速くしたのではなく絞りを外したことになる
        self._throttle_lock = threading.Lock()
        # キャッシュと統計を守る。間隔の錠とは**別にする** ── 同じ錠にすると、
        # 眠っている間キャッシュが読めず、並行にした意味が消える
        self._state_lock = threading.Lock()
        self.stats: dict[str, int] = {
            "queries": 0,
            "cache_hits": 0,
            "retries": 0,
            #: 一時的失敗で次のリゾルバに移った回数（待たない）
            "failovers": 0,
            "failures": 0,
            # DESIGN.md P4 が要求するメトリクス
            "tcp_fallback": 0,
            "tcp_failed": 0,
        }
        #: 引けなかった理由の見本（文言が違うものを先頭から数件）。**件数だけでは
        #: 直し方が決まらない** ── 2026-10 の米国計測では P2/P3 の約1割が
        #: `ERROR` で落ちたが、何のエラーかが manifest に残っていなかった
        self.error_samples: list[str] = []
        #: スレッドごとの UDP ソケット（UDP_SOCKET_REUSE 本ごとに開き直す）
        self._local = threading.local()
        self._sockets: list[socket.socket] = []

    def _udp_socket(self, nameserver: str) -> socket.socket:
        """このスレッドの UDP ソケットを返す。使い切ったら開き直す。"""
        family = socket.AF_INET6 if ":" in nameserver else socket.AF_INET
        socks = getattr(self._local, "socks", None)
        if socks is None:
            socks = self._local.socks = {}
        entry = socks.get(family)
        if entry is None or entry[1] >= UDP_SOCKET_REUSE:
            if entry is not None:
                entry[0].close()
            entry = [dns.query.make_socket(family, socket.SOCK_DGRAM), 0]
            socks[family] = entry
            with self._state_lock:
                self._sockets = [x for x in self._sockets if x.fileno() != -1]
                self._sockets.append(entry[0])
        entry[1] += 1
        return entry[0]

    def close(self) -> None:
        """開いている UDP ソケットをすべて閉じる。"""
        with self._state_lock:
            for sock in self._sockets:
                sock.close()
            self._sockets = []

    def _throttle(self) -> None:
        """次の1本を投げてよい時刻まで待つ。**全スレッドで1つの間隔。**

        錠を保ったまま眠る。こうすると「投げる瞬間」だけが直列になり、
        応答を待つ時間は重なる。錠の外で眠ると全スレッドが同じ時刻に
        目を覚まして一斉に投げるので、絞っている意味が無くなる。
        """
        if self.min_interval <= 0:
            return
        with self._throttle_lock:
            wait = self.min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()

    # -- 共有状態に触ってよいのは、この3つだけ ----------------------------
    #
    # **錠を1か所忘れても、少ない件数では落ちない。** 触る場所を散らすと
    # 「どこかに錠の無い経路がある」状態に気付けないので、出入口を絞る。
    # 検査（tests/test_dns_concurrency.py）が、ここ以外で `_cache` と
    # `stats` に触っていないことを確かめている。

    def _cache_get(self, key: tuple[str, str]) -> DnsAnswer | None:
        if self._cache is None:
            return None
        with self._state_lock:
            hit = self._cache.get(key)
            if hit is not None:
                self.stats["cache_hits"] = self.stats.get("cache_hits", 0) + 1
            return hit

    def _cache_put(self, key: tuple[str, str], answer: DnsAnswer) -> DnsAnswer:
        """入れた結果を返す。**先に入った方を勝たせる** ── 同じ名前を同時に
        引いた場合に、呼び出し側ごとに違う答えを返さないため。"""
        if self._cache is None:
            return answer
        with self._state_lock:
            return self._cache.setdefault(key, answer)

    def _bump(self, key: str, n: int = 1) -> None:
        """統計を数える。**加算が競合すると原則4の数字が狂う。**"""
        with self._state_lock:
            self.stats[key] = self.stats.get(key, 0) + n

    def _note_error(self, rcode: str, error: str | None) -> None:
        """引けなかった理由の見本を残す。文言が違うものを先頭から数件だけ。"""
        sample = f"{rcode}: {error}" if error else rcode
        with self._state_lock:
            if len(self.error_samples) < ERROR_SAMPLES and sample not in self.error_samples:
                self.error_samples.append(sample)

    def query(self, name: str, rtype: str) -> DnsAnswer:
        key = (name.rstrip(".").lower(), rtype.upper())
        hit = self._cache_get(key)
        if hit is not None:
            return hit

        # **問い合わせは錠の外で行う。** 中でやると1本ずつしか飛ばない
        return self._cache_put(key, self._query_uncached(key[0], key[1]))

    def _query_uncached(self, name: str, rtype: str) -> DnsAnswer:
        """UDP で引き、truncated なら TCP に切り替える。

        DESIGN.md P4 のステートマシンに沿っている。
          NOERROR(answers>0)        -> observed=true,  record_present=true
          NOERROR(answers=0/NODATA) -> observed=true,  record_present=false  リトライ不要
          NXDOMAIN                  -> observed=true,  record_present=false
          TC=1                      -> TCP で再問い合わせ
          SERVFAIL/REFUSED/TIMEOUT  -> すぐ次のリゾルバへ。全部だめなら backoff して
                                       もう一巡（retries 回まで）
          全リゾルバ枯渇             -> observed=false, record_present=null

        **待つのは一巡したあとだけにする。** 以前は1台目に backoff（1・3・9秒）
        を挟んで投げ直し尽くしてから2台目に移っていた。2026-10-31 の米国計測
        （run 41188787298）では投げ直しが 37,517 本（全体の34%）あり、P4 は
        1ドメイン 11 秒かかって持ち時間で止まった。一時的に詰まっているのは
        たいてい1台で、残りの2台はすぐ答える。投げる総数の上限
        （(retries+1) × リゾルバ数）は変わらず、待つ時間の上限は3分の1になる。
        """
        started = time.monotonic()
        rdtype = dns.rdatatype.from_text(rtype)
        # **DNS の名前として書けないものは問い合わせずに返す。** 米国 2026-11-07
        # の P3 が `dns.name.BadEscape`（`\999` のような書き方）1件で丸ごと
        # 止まった。名前が無いのではなく「引けなかった」として返す（原則5）
        try:
            dns.name.from_text(name)
        except dns.exception.DNSException as exc:
            self._bump("bad_names")
            self._note_error("BADNAME", f"{type(exc).__name__}: {name[:80]!r}")
            return DnsAnswer(
                name=name,
                rtype=rtype,
                observed=False,
                record_present=None,
                rcode="BADNAME",
                error=f"DNS の名前として書けない: {type(exc).__name__}"[:300],
                duration_ms=_ms(started),
            )
        last_error: str | None = None
        last_rcode = "TIMEOUT"

        nameservers = self.nameservers or ["127.0.0.1"]
        for attempt in range(self.retries + 1):
            if attempt:
                # 全リゾルバが一時的失敗を返した。少し待ってからもう一巡
                delay = self.backoff[min(attempt - 1, len(self.backoff) - 1)]
                self._bump("retries")
                time.sleep(delay)
            for index, nameserver in enumerate(nameservers):
                if index:
                    self._bump("failovers")
                self._throttle()
                self._bump("queries")
                query = dns.message.make_query(name, rdtype, want_dnssec=self.want_dnssec)
                try:
                    resp = dns.query.udp(
                        query,
                        nameserver,
                        timeout=self.timeout,
                        sock=self._udp_socket(nameserver),
                        # 使い回すソケットには、時間切れにした前の問い合わせへの
                        # 応答や、別のリゾルバからの応答が遅れて届く。読み捨てる
                        ignore_unexpected=True,
                        ignore_errors=True,
                    )
                except dns.exception.Timeout as exc:
                    last_rcode, last_error = "TIMEOUT", str(exc)[:200]
                    # どのリゾルバで詰まったかを残す。1台に偏るなら相手側、
                    # 全部に出るならこちらの経路の問題
                    self._bump(f"timeouts@{nameserver}")
                except OSError as exc:
                    last_rcode, last_error = "NETWORK", str(exc)[:200]
                except dns.exception.DNSException as exc:
                    last_rcode, last_error = "ERROR", f"{type(exc).__name__}: {exc}"[:200]
                else:
                    used_tcp = False
                    if resp.flags & dns.flags.TC:
                        # 512バイトを超える応答。TXT が多いドメインで普通に起きる
                        self._bump("tcp_fallback")
                        try:
                            resp = dns.query.tcp(query, nameserver, timeout=self.tcp_timeout)
                            used_tcp = True
                        # **EOFError も捕まえる。** 相手が TCP の接続を応答の
                        # 途中で閉じると、dnspython は OSError ではなく
                        # EOFError("EOF") を出す。2026-12-04 の米国の再試行は
                        # これが1件出ただけで P2 全体が落ちた（41 分の CT の
                        # 候補集めが捨てられ、前の試行の候補で gold が書かれた）
                        except (dns.exception.DNSException, OSError, EOFError) as exc:
                            self._bump("tcp_failed")
                            self._bump("failures")
                            self._note_error("TRUNCATED_TCP_UNAVAILABLE", str(exc)[:200])
                            return DnsAnswer(
                                name=name,
                                rtype=rtype,
                                observed=False,
                                record_present=None,
                                rcode="TRUNCATED_TCP_UNAVAILABLE",
                                error=(
                                    "UDP応答が truncated で TCP/53 に切り替えたが失敗した。"
                                    f"経路が TCP/53 を通していない可能性がある: {exc}"
                                )[:300],
                                duration_ms=_ms(started),
                            )

                    return self._from_response(
                        name, rtype, rdtype, resp, started, used_tcp=used_tcp
                    )

                # ここに来たのは一時的失敗。待たずに次のリゾルバへ

        self._bump("failures")
        self._note_error(last_rcode, last_error)
        return DnsAnswer(
            name=name,
            rtype=rtype,
            observed=False,
            record_present=None,
            rcode=last_rcode,
            error=last_error,
            duration_ms=_ms(started),
        )

    def _from_response(
        self, name: str, rtype: str, rdtype: int, resp, started: float, used_tcp: bool = False
    ) -> DnsAnswer:
        rcode = dns.rcode.to_text(resp.rcode())
        ad = bool(resp.flags & dns.flags.AD) if self.want_dnssec else None
        if rcode == "NXDOMAIN":
            return DnsAnswer(
                name=name,
                rtype=rtype,
                observed=True,
                record_present=False,
                rcode="NXDOMAIN",
                duration_ms=_ms(started),
                authenticated_data=ad,
                used_tcp=used_tcp,
            )
        if rcode not in ("NOERROR",):
            # SERVFAIL / REFUSED は「取れなかった」。無かったのではない
            return DnsAnswer(
                name=name,
                rtype=rtype,
                observed=False,
                record_present=None,
                rcode=rcode,
                duration_ms=_ms(started),
            )

        values: list[str] = []
        txt_strings: list[list[str]] = []
        cname_chain: list[str] = []
        for rrset in resp.answer:
            if rrset.rdtype == dns.rdatatype.CNAME and rdtype != dns.rdatatype.CNAME:
                # 辿った途中の CNAME。record_present には数えないが捨てない。
                # DKIM の委譲先はここにしか現れない
                for rdata in rrset:
                    cname_chain.append(str(rdata.target).rstrip(".").lower())
                continue
            if rrset.rdtype != rdtype:
                continue  # 求めた型でも CNAME でもない rrset は数えない
            for rdata in rrset:
                if rtype == "TXT":
                    chunks = [b.decode("utf-8", errors="replace") for b in rdata.strings]
                    txt_strings.append(chunks)
                    values.append("".join(chunks))
                elif rtype == "MX":
                    values.append(str(rdata.exchange))
                else:
                    values.append(rdata.to_text())

        return DnsAnswer(
            name=name,
            rtype=rtype,
            observed=True,
            record_present=len(values) > 0,
            rcode="NOERROR" if values else "NODATA",
            values=values,
            txt_strings=txt_strings,
            cname_chain=cname_chain,
            duration_ms=_ms(started),
            authenticated_data=ad,
            used_tcp=used_tcp,
        )


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


class StaticResolver:
    """テストと再現のための固定応答リゾルバ。

    `{(name, rtype): DnsAnswer}` を渡す。未登録の名前は NODATA を返す
    （「レコードが無い」であって「取れなかった」ではない）。
    テストが実際の DNS に出ないための仕組みで、本番では使わない。
    """

    def __init__(self, answers: dict[tuple[str, str], DnsAnswer] | None = None) -> None:
        self.answers = answers or {}
        self.calls: list[tuple[str, str]] = []

    def query(self, name: str, rtype: str) -> DnsAnswer:
        key = (name.rstrip(".").lower(), rtype.upper())
        self.calls.append(key)
        hit = self.answers.get(key)
        if hit is not None:
            return hit
        return DnsAnswer(
            name=key[0], rtype=key[1], observed=True, record_present=False, rcode="NODATA"
        )


def make_answer(
    name: str,
    rtype: str,
    values: list[str] | None = None,
    *,
    observed: bool = True,
    rcode: str | None = None,
    cname_chain: list[str] | None = None,
) -> DnsAnswer:
    """テスト用のヘルパ。"""
    vals = values or []
    return DnsAnswer(
        cname_chain=cname_chain or [],
        name=name.rstrip(".").lower(),
        rtype=rtype.upper(),
        observed=observed,
        record_present=(len(vals) > 0) if observed else None,
        rcode=rcode or ("NOERROR" if vals else "NODATA"),
        values=vals,
        txt_strings=[[v] for v in vals] if rtype.upper() == "TXT" else [],
    )


def shuffled(items: list[str], seed: int | None = None) -> list[str]:
    """ドメイン順をシャッフルする。

    同一権威DNSへの連続クエリを避けるための作法（DESIGN.md P4 実装メモ）。
    seed を渡せば再現可能。
    """
    out = list(items)
    random.Random(seed).shuffle(out)
    return out
