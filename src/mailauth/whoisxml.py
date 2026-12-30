"""WhoisXML API の Reverse WHOIS（Domain Research Suite）で、社名からドメインを引く。

**何のための経路か。** 会社名から新しい登録ドメインを見つける経路は、これまで
crt.sh の組織名検索（証明書の O=）しか無かった。crt.sh は無料で応答の保証が
なく、2026-12 は落ちている時間が長く、残りが 5,000 社近く積み上がった。
WHOIS の登録組織名なら、証明書の種類（OV/EV）にもよらない。

**規約。** WhoisXML API の利用規約は、取得したデータとその派生物を契約者の
組織の外に出すことを禁じている（社内利用のみ）。このリポジトリは公開なので、
ここで取ったものは**暗号化してしか置かない**（sealed.py）。ログには件数と
誤りの種類だけを出し、社名とドメインの組を出さない。結果を見られるのは、
Basic 認証の内側のサイト（運営者の組織の中の人だけ、運営者の確認 2026-12-30）。

資料（2026-12-30 に読んだもの）:
  https://reverse-whois.whoisxmlapi.com/api/documentation/making-requests
  https://reverse-whois.whoisxmlapi.com/api/documentation/advanced-search
  https://reverse-whois.whoisxmlapi.com/api/documentation/output-format

- `POST https://reverse-whois.whoisxmlapi.com/api/v2`
- `mode: preview` は件数だけを返し、**クレジットを使わない**。`purchase` は
  一覧（1回最大 10,000 件）を返し、1回 1 クレジット
- 1秒 30 回まで。超えると次の秒まで断られる
- `advancedSearchTerms` の `RegistrantContact.Organization` に `exactMatch: true`
  を付けると、登録組織名が（大文字小文字を除いて）完全に一致するものだけになる

**完全一致で引く。** 部分一致だと他社を拾う（BACKLOG：「名前の一部が含まれる」
で突き合わせたら 15 社中 4 社が他社だった。area.co.jp は Area,Inc.）。法人格の語
（Corporation / Co., Ltd.）は落とさない ── 落とすと別会社に近づく方向にしか
働かない（ctlog.normalize_org と同じ考え方）。
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .sealed import SealedError, read_sealed, write_sealed

ENDPOINT = "https://reverse-whois.whoisxmlapi.com/api/v2"
#: 資料の上限は 1秒 30 回。**上限まで使わない**（他の用途と枠を分け合う余地を残す）
DEFAULT_RPS = 10.0
#: 1回の応答の上限（資料）。これに達したら次のページがある
PAGE_LIMIT = 10_000
#: 1つの名前で取るページ数の上限。10,000 件を超える会社は、ブランド保護で
#: 大量に持っている会社で、メールに使うものはその一部にすぎない
DEFAULT_MAX_PAGES = 2
FIELD_ORG = "RegistrantContact.Organization"

USER_AGENT = "mailauth-observatory"


@dataclass
class OrgLookup:
    """1つの名前で引いた結果。"""

    term: str
    count: int | None = None
    domains: list[str] = field(default_factory=list)
    #: 件数が取れたページの上限を超えていた（取りきれていない）
    truncated: bool = False
    from_cache: bool = False
    error: str | None = None
    error_kind: str | None = None


class ReverseWhoisClient:
    """Reverse WHOIS を引く。**キャッシュは暗号化して月ごとに持つ。**

    鍵の値は持つだけで、ログにも例外にも出さない。ヘッダで送る
    （`X-Authentication-Token`、資料にある方法）ので、本文やURLにも入らない。
    """

    def __init__(
        self,
        api_key: str,
        *,
        cache_dir: Path | None = None,
        cache_key: bytes | None = None,
        rps: float = DEFAULT_RPS,
        timeout: float = 60.0,
        retries: int = 3,
        max_pages: int = DEFAULT_MAX_PAGES,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("API キーが空")
        self._api_key = api_key.strip()
        self.cache_dir = cache_dir
        self.cache_key = cache_key
        self.min_interval = 1.0 / rps if rps > 0 else 0.0
        self.retries = retries
        self.max_pages = max_pages
        self._sleep = sleep
        self._client = httpx.Client(
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
        )
        self._lock = threading.Lock()
        self._next_at = 0.0
        #: 件数だけの問い合わせ（クレジットを使わない）
        self.previews = 0
        #: 一覧の問い合わせ（1回 1 クレジット）
        self.purchases = 0
        self.errors_by_kind: dict[str, int] = {}
        #: 続けても無駄な誤り（鍵が違う、クレジットが無い）。立ったら以後は引かない
        self.stopped: str | None = None

    def close(self) -> None:
        self._client.close()

    # -- 内部 ---------------------------------------------------------------

    def _throttle(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._next_at - now
            self._next_at = max(now, self._next_at) + self.min_interval
        if wait > 0:
            self._sleep(wait)

    def _note(self, kind: str) -> None:
        with self._lock:
            self.errors_by_kind[kind] = self.errors_by_kind.get(kind, 0) + 1

    def _post(self, body: dict) -> tuple[dict | None, str | None, str | None]:
        """1回引く。返すのは（応答、誤りの文、誤りの種類）。"""
        last_err, last_kind = "応答なし", "other"
        for attempt in range(self.retries + 1):
            if self.stopped:
                return None, self.stopped, "stopped"
            self._throttle()
            try:
                resp = self._client.post(
                    ENDPOINT,
                    content=json.dumps(body),
                    headers={"X-Authentication-Token": self._api_key},
                )
            except httpx.TimeoutException:
                last_err, last_kind = "時間切れ", "timeout"
            except httpx.HTTPError as exc:
                # **例外の文をそのまま出さない。** URL は出るが鍵は出ない。それでも
                # 種類だけにしておく（応答の本文を含む例外があっても漏らさない）
                last_err, last_kind = f"通信の誤り（{type(exc).__name__}）", "network"
            else:
                status = resp.status_code
                if status == 200:
                    try:
                        return resp.json(), None, None
                    except ValueError:
                        last_err, last_kind = "応答が JSON でない", "bad_json"
                elif status in (401, 403):
                    self.stopped = f"鍵が受け付けられない（HTTP {status}）"
                    self._note("auth")
                    return None, self.stopped, "auth"
                elif status == 402 or _mentions_credits(resp):
                    self.stopped = f"クレジットが足りない（HTTP {status}）"
                    self._note("no_credits")
                    return None, self.stopped, "no_credits"
                elif status == 429:
                    last_err, last_kind = "回数の上限（HTTP 429）", "rate_limited"
                    self._sleep(1.0 + attempt)
                elif 500 <= status:
                    last_err, last_kind = f"相手の誤り（HTTP {status}）", "http_5xx"
                else:
                    # 400 など。**投げ直しても直らない**ので、ここで返す
                    self._note(f"http_{status}")
                    return None, f"受け付けられない（HTTP {status}）", f"http_{status}"
            if attempt < self.retries:
                self._sleep(min(2.0 * (attempt + 1), 10.0))
        self._note(last_kind)
        return None, last_err, last_kind

    def _body(self, term: str, mode: str, search_after: str | None = None) -> dict:
        body: dict = {
            "searchType": "current",
            "mode": mode,
            "punycode": True,
            "advancedSearchTerms": [
                {"field": FIELD_ORG, "term": term, "exactMatch": True},
            ],
        }
        if search_after:
            body["searchAfter"] = search_after
        return body

    def _cache_path(self, term: str) -> Path | None:
        if self.cache_dir is None or self.cache_key is None:
            return None
        # **ファイル名に社名を出さない**（キャッシュの一覧は誰でも見られうる）
        digest = hashlib.sha256(_cache_term(term).encode("utf-8")).hexdigest()[:32]
        return self.cache_dir / f"{digest}.sealed"

    def _cache_get(self, term: str) -> OrgLookup | None:
        path = self._cache_path(term)
        if path is None or not path.is_file():
            return None
        try:
            payload = json.loads(read_sealed(path, self.cache_key))
        except (SealedError, ValueError):
            return None
        if _cache_term(payload.get("term", "")) != _cache_term(term):
            return None
        return OrgLookup(
            term=term,
            count=payload.get("count"),
            domains=list(payload.get("domains", [])),
            truncated=bool(payload.get("truncated")),
            from_cache=True,
        )

    def _cache_put(self, result: OrgLookup) -> None:
        path = self._cache_path(result.term)
        if path is None or result.error:
            return
        data = {
            "term": result.term,
            "count": result.count,
            "domains": result.domains,
            "truncated": result.truncated,
        }
        write_sealed(path, json.dumps(data, ensure_ascii=False).encode("utf-8"), self.cache_key)

    # -- 公開 ---------------------------------------------------------------

    def lookup(self, term: str) -> OrgLookup:
        """登録組織名が `term` と完全一致するドメインを引く。

        先に件数だけを見て（無料）、0 件なら一覧を取らない。
        """
        term = " ".join((term or "").split())
        if not term:
            return OrgLookup(term=term, error="名前が空", error_kind="empty")
        cached = self._cache_get(term)
        if cached is not None:
            return cached

        data, err, kind = self._post(self._body(term, "preview"))
        with self._lock:
            self.previews += 1
        if err:
            return OrgLookup(term=term, error=err, error_kind=kind)
        count = _int(data.get("domainsCount"))
        result = OrgLookup(term=term, count=count)
        if not count:
            result.count = 0
            self._cache_put(result)
            return result

        seen: dict[str, None] = {}
        search_after: str | None = None
        for _page in range(self.max_pages):
            data, err, kind = self._post(self._body(term, "purchase", search_after))
            with self._lock:
                self.purchases += 1
            if err:
                result.error, result.error_kind = err, kind
                break
            for item in data.get("domainsList") or []:
                name = item.get("domainName") if isinstance(item, dict) else item
                name = str(name or "").strip().rstrip(".").lower()
                if name:
                    seen.setdefault(name, None)
            search_after = data.get("nextPageSearchAfter")
            if not search_after:
                break
        else:
            result.truncated = bool(search_after)
        result.domains = sorted(seen)
        if result.error is None:
            self._cache_put(result)
        return result


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _cache_term(term: str) -> str:
    return " ".join((term or "").split()).casefold()


def _mentions_credits(resp: httpx.Response) -> bool:
    if resp.status_code < 400:
        return False
    try:
        text = resp.text[:500].lower()
    except Exception:  # noqa: BLE001
        return False
    return "credit" in text or "balance" in text


# ---------------------------------------------------------------------------
# 社名の表記ゆれ
# ---------------------------------------------------------------------------

#: 末尾の法人格の書き方の違い。**同じ法人格どうしだけを入れ替える**（落とさない）
_SUFFIX_GROUPS: list[list[str]] = [
    [
        "Co., Ltd.", "Co.,Ltd.", "Co., Ltd", "Co.,Ltd", "Co. Ltd.",
        "Company Limited", "Company, Limited",
    ],
    ["Corporation", "Corp.", "Corp"],
    ["Incorporated", "Inc.", "Inc"],
    ["Limited", "Ltd.", "Ltd"],
    ["Holdings, Inc.", "Holdings Inc.", "Holdings,Inc."],
]

#: 1社で試す表記の上限。件数だけの問い合わせは無料だが、時間はかかる
MAX_VARIANTS = 8


def org_variants(name: str | None) -> list[str]:
    """社名から、登録組織名として書かれていそうな表記を作る。

    句読点と略し方の違いだけを吸収する。語を足したり落としたりはしない。
    日本語の社名はそのまま（WHOIS の [組織名] は登記どおりに書かれる）。
    """
    base = " ".join((name or "").split())
    if not base:
        return []
    # **大文字小文字は問い合わせ側が無視する**（資料：case insensitive）。
    # 大文字小文字だけが違う表記は1つにまとめる
    out: dict[str, str] = {base.casefold(): base}

    def add(text: str) -> None:
        out.setdefault(text.casefold(), text)

    lowered = base.casefold()
    matched = False
    for group in _SUFFIX_GROUPS:
        # 長い書き方から当てる（`Co., Ltd.` を `Ltd.` と読まない）
        for form in sorted(group, key=len, reverse=True):
            if lowered.endswith(form.casefold()):
                stem = base[: len(base) - len(form)].rstrip(" ,")
                if stem:
                    for other in group:
                        add(f"{stem} {other}")
                        # 米国式の `Airbnb, Inc.`。読点の有無だけの違い
                        if other.startswith(("Inc", "Ltd")):
                            add(f"{stem}, {other}")
                matched = True
                break
        if matched:
            break
    if re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", base):
        add(base.replace(" ", "").replace("\u3000", ""))
    return list(out.values())[:MAX_VARIANTS]
