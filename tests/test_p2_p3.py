"""P2 ドメイン候補生成 と P3 メールドメイン確定。

テストは一切ネットワークに出ない。DNS と crt.sh は注入で置き換える。
"""

from __future__ import annotations

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from mailauth.contracts import ENTITY_ARROW_SCHEMA, Confidence, DomainRole, MeasureTier
from mailauth.ctlog import CtResult, StaticCtSource, _extract
from mailauth.io import read_parquet
from mailauth.p1_population import run as run_p1
from mailauth.p2_candidates import MissingInputError as P2MissingInput
from mailauth.p2_candidates import run as run_p2
from mailauth.p2_candidates.runner import (
    candidate_id,
    load_report_vendor_patterns,
    match_report_vendor,
)
from mailauth.p3_domains import MissingInputError as P3MissingInput
from mailauth.p3_domains import run as run_p3
from mailauth.p3_domains.classify import (
    Probe,
    assign_tier,
    classify_confidence,
    classify_role,
    evidence_count,
)
from mailauth.paths import phase_output
from mailauth.resolver import StaticResolver, make_answer, shuffled

RUN = "2026-08"

#: 3社に起点ドメインを与える。gBizINFO が無い環境でも P2 を検証できるように
SEED_DOMAINS = {
    "jp:1234567890123": "sample-info.co.jp",
    "jp:2234567890123": "sample-motor.co.jp",
    "jp:3234567890123": "sample-bank.co.jp",
}

ANSWERS = {
    # 送信している主ドメイン（M365）
    ("sample-info.co.jp", "MX"): make_answer(
        "sample-info.co.jp", "MX", ["sample-info-co-jp.mail.protection.outlook.com."]
    ),
    ("sample-info.co.jp", "TXT"): make_answer(
        "sample-info.co.jp", "TXT", ["v=spf1 include:spf.protection.outlook.com -all"]
    ),
    ("_dmarc.sample-info.co.jp", "TXT"): make_answer(
        "_dmarc.sample-info.co.jp",
        "TXT",
        ["v=DMARC1; p=reject; rua=mailto:agg@sample-info.co.jp,mailto:x@dmarc25.jp"],
    ),
    # 配信専用の関連ドメイン
    ("sample-info-mail.jp", "MX"): make_answer("sample-info-mail.jp", "MX", ["mx.sample.jp."]),
    ("sample-info-mail.jp", "TXT"): make_answer(
        "sample-info-mail.jp", "TXT", ["v=spf1 include:amazonses.com ~all"]
    ),
    # 模範的に固められたパークドメイン（Null MX + -all + p=reject）
    ("cdn-sample.net", "MX"): make_answer("cdn-sample.net", "MX", ["."]),
    ("cdn-sample.net", "TXT"): make_answer("cdn-sample.net", "TXT", ["v=spf1 -all"]),
    ("_dmarc.cdn-sample.net", "TXT"): make_answer(
        "_dmarc.cdn-sample.net", "TXT", ["v=DMARC1; p=reject; sp=reject"]
    ),
    # SPF redirect で別ドメインを指す
    ("sample-motor.co.jp", "MX"): make_answer("sample-motor.co.jp", "MX", ["mx.iphmx.com."]),
    ("sample-motor.co.jp", "TXT"): make_answer(
        "sample-motor.co.jp", "TXT", ["v=spf1 redirect=_spf.sample-motor-group.jp"]
    ),
    # MX 無し + -all → 意図的な送信禁止
    ("sample-bank.co.jp", "TXT"): make_answer("sample-bank.co.jp", "TXT", ["v=spf1 -all"]),
}

CT = StaticCtSource(
    {
        "sample-info.co.jp": ["sample-info.co.jp", "sample-info-mail.jp", "cdn-sample.net"],
        "sample-motor.co.jp": ["sample-motor.co.jp"],
    }
)


@pytest.fixture
def seeded_run(edinet_sample):
    """P1 を回し、3社に official_domain を与えた状態を作る。"""
    run_p1(
        config="configs/populations/jp-all-listed.yaml",
        run_id=RUN,
        source_file=str(edinet_sample),
        # **テストはネットワークに出ない**（Wikidata は鍵が要らないので、
        # 指定しないと本当に WDQS を叩く）
        offline=True,
    )
    path = phase_output(RUN, "p1_population", "entities.parquet")
    df = pd.read_parquet(path)
    df["official_domain"] = df["entity_id"].map(SEED_DOMAINS)
    df["official_url"] = df["official_domain"].apply(
        lambda d: f"https://www.{d}" if isinstance(d, str) else None
    )
    pq.write_table(
        pa.Table.from_pandas(df, schema=ENTITY_ARROW_SCHEMA, preserve_index=False),
        path,
        compression="zstd",
    )
    return path


def _run_p2(**kw):
    return run_p2(run_id=RUN, resolver=StaticResolver(ANSWERS), ct_source=CT, **kw)


def _run_p3(**kw):
    return run_p3(run_id=RUN, resolver=StaticResolver(ANSWERS), **kw)


def candidates() -> pd.DataFrame:
    df = read_parquet(phase_output(RUN, "p2_candidates", "domain_candidates.parquet"))
    assert df is not None
    return df


def domains() -> pd.DataFrame:
    df = read_parquet(phase_output(RUN, "p3_domains", "domains.parquet"))
    assert df is not None
    return df


# ===========================================================================
# P2
# ===========================================================================


def test_p2_requires_p1_output():
    """前工程が無ければ空の結果を作らず理由を添えて止める。"""
    with pytest.raises(P2MissingInput, match="p1-population"):
        _run_p2()


def test_p2_uses_all_four_discovery_paths(seeded_run):
    result = _run_p2()
    assert result["status"] == "success"
    methods = result["breakdown"]["by_discovery_method"]
    assert methods["official_url"] == 3
    assert methods["ct_log"] >= 3
    assert methods["spf_redirect"] == 1  # sample-motor の redirect
    assert methods["dmarc_rua"] == 1  # 自社ドメイン宛の rua のみ


def test_p2_excludes_third_party_report_vendors(seeded_run):
    """rua が第三者サービスなら、その企業のドメインではない。

    dmarc25.jp を候補に入れると数百社に紐づき、他社のドメインを計測してしまう。
    """
    result = _run_p2()
    assert "dmarc25.jp" not in set(candidates()["domain"])
    assert result["breakdown"]["dmarc_report_vendors"] == {"TwoFive": 1}


def test_p2_normalizes_to_etld_plus_one(seeded_run):
    _run_p2()
    for domain in candidates()["domain"]:
        # サブドメインが残っていたら候補が爆発する
        assert not domain.startswith("www.")
        assert domain == domain.lower()


def test_p2_records_same_domain_from_multiple_paths(seeded_run):
    """同じドメインが複数経路で見つかったら、経路ごとに行を残す。

    確度判定で「独立した裏付けが何件あるか」を数えるため。
    """
    _run_p2()
    df = candidates()
    rows = df[df["domain"] == "sample-info.co.jp"]
    assert set(rows["discovery_method"]) >= {"official_url", "ct_log"}


def test_p2_reports_entities_with_zero_candidates(seeded_run):
    """起点ドメインが無い企業は候補ゼロ。黙って消さず数える。"""
    result = _run_p2()
    # 17社のうち起点を与えたのは3社
    assert result["breakdown"]["entities_with_zero_candidates"] == 14
    assert result["counts"]["success"] == 3


def test_p2_warns_when_no_seed_domains_at_all(edinet_sample):
    """gBizINFO トークンが無いと起点が1件も無い。それを大きく警告する。"""
    run_p1(
        config="configs/populations/jp-all-listed.yaml",
        run_id=RUN,
        source_file=str(edinet_sample),
        # **テストはネットワークに出ない**（Wikidata は鍵が要らないので、
        # 指定しないと本当に WDQS を叩く）
        offline=True,
    )
    result = _run_p2()
    codes = {w["code"] for w in result["warnings"]}
    assert "NO_SEED_DOMAINS" in codes
    message = next(w["message"] for w in result["warnings"] if w["code"] == "NO_SEED_DOMAINS")
    assert "MAILAUTH_GBIZINFO_TOKEN" in message


def test_p2_manual_dictionary(seeded_run, tmp_path, monkeypatch):
    """人手でグループ会社を追加できる経路を必ず用意する（DESIGN.md P2）。"""
    import yaml

    from mailauth import paths

    manual = tmp_path / "manual.csv"
    manual.write_text(
        "entity_id,domain,note,added\n"
        "jp:1234567890123,sample-group.co.jp,IRサイトに記載,2026-08-03\n",
        encoding="utf-8",
    )
    base = yaml.safe_load(
        (paths.repo_root() / "configs/candidates.yaml").read_text(encoding="utf-8")
    )
    base["manual_domains"] = str(manual)
    cfg = tmp_path / "candidates.yaml"
    cfg.write_text(yaml.safe_dump(base, allow_unicode=True), encoding="utf-8")

    _run_p2(config=str(cfg))
    df = candidates()
    row = df[df["domain"] == "sample-group.co.jp"]
    assert len(row) == 1
    assert row.iloc[0]["discovery_method"] == "manual"
    assert row.iloc[0]["source_detail"] == "IRサイトに記載"


def test_p2_is_idempotent(seeded_run):
    _run_p2()
    path = phase_output(RUN, "p2_candidates", "domain_candidates.parquet")
    first = path.read_bytes()
    _run_p2()
    assert path.read_bytes() == first


class _SlowResolver(StaticResolver):
    """応答に時間がかかる固定応答リゾルバ。同時に何本待っていたかを数える。"""

    def __init__(self, answers, delay: float = 0.05) -> None:
        import threading

        super().__init__(answers)
        self.delay = delay
        self.lock = threading.Lock()
        self.in_flight = 0
        self.max_in_flight = 0

    def query(self, name, rtype):
        import time

        with self.lock:
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            time.sleep(self.delay)
            with self.lock:
                return super().query(name, rtype)
        finally:
            with self.lock:
                self.in_flight -= 1


def _p2_config(tmp_path, concurrency: int) -> str:
    import yaml

    from mailauth import paths

    base = yaml.safe_load(
        (paths.repo_root() / "configs/candidates.yaml").read_text(encoding="utf-8")
    )
    base["resolver"]["concurrency"] = concurrency
    cfg = tmp_path / f"candidates-{concurrency}.yaml"
    cfg.write_text(yaml.safe_dump(base, allow_unicode=True), encoding="utf-8")
    return str(cfg)


def test_p2_起点のDNSは応答待ちを重ねる(seeded_run, tmp_path):
    """**1社ずつ引くと往復が積み上がる。**

    2026-10 の米国計測で P2 は2時間10分かかり、crt.sh が即座に返って
    いたのに1社1.5秒かかっていた。1社2本の DNS を1本ずつ引いていた。
    """
    resolver = _SlowResolver(ANSWERS)
    run_p2(run_id=RUN, resolver=resolver, ct_source=CT, config=_p2_config(tmp_path, 4))
    assert resolver.max_in_flight > 1, "起点の DNS を1本ずつしか引いていない"


def test_p2_並行でも問い合わせと候補が変わらない(seeded_run, tmp_path):
    """**先に引いた応答を使うこと。** 使わずに引き直すと、本数が倍になる。"""
    from collections import Counter

    path = phase_output(RUN, "p2_candidates", "domain_candidates.parquet")

    serial = _SlowResolver(ANSWERS, delay=0)
    run_p2(run_id=RUN, resolver=serial, ct_source=CT, config=_p2_config(tmp_path, 1))
    serial_out = pd.read_parquet(path)

    parallel = _SlowResolver(ANSWERS, delay=0)
    run_p2(run_id=RUN, resolver=parallel, ct_source=CT, config=_p2_config(tmp_path, 4))
    parallel_out = pd.read_parquet(path)

    assert Counter(parallel.calls) == Counter(serial.calls)
    seeds = set(SEED_DOMAINS.values())
    dup = [k for k, n in Counter(parallel.calls).items() if n > 1 and k[0] in seeds]
    assert not dup, f"先に引いた応答を使わず、引き直している: {dup}"
    pd.testing.assert_frame_equal(
        serial_out.drop(columns=["run_id"], errors="ignore"),
        parallel_out.drop(columns=["run_id"], errors="ignore"),
    )


def test_p2_dry_run_writes_nothing(seeded_run):
    result = _run_p2(dry_run=True)
    assert result["outputs"] == []
    assert not phase_output(RUN, "p2_candidates", "domain_candidates.parquet").exists()


def test_candidate_id_is_deterministic():
    a = candidate_id("jp:1", "example.jp", "ct_log")
    assert a == candidate_id("jp:1", "example.jp", "ct_log")
    assert a != candidate_id("jp:1", "example.jp", "manual")


def test_report_vendor_matching():
    patterns = load_report_vendor_patterns()
    assert match_report_vendor("dmarc25.jp", patterns) == "TwoFive"
    assert match_report_vendor("example.co.jp", patterns) is None


# -- CT ログの正規化 ---------------------------------------------------------


def test_ct_extract_collapses_to_apex_and_dedupes():
    """CT は1ドメインに数千件返すことがある。apex に丸めないと候補が爆発する。"""
    rows = [
        {"name_value": "www.example.co.jp\nmail.example.co.jp\n*.example.co.jp"},
        {"name_value": "shop.example.jp"},
        {"name_value": ""},
    ]
    result = _extract("example.co.jp", rows)
    assert result.found == ["example.co.jp", "example.jp"]
    assert result.raw_names == 4  # 正規化前の件数も記録する


# ===========================================================================
# P3 確度判定（システムの中核）
# ===========================================================================


def test_p3_requires_p2_output(seeded_run):
    with pytest.raises(P3MissingInput, match="p2-candidates"):
        _run_p3()


@pytest.mark.parametrize(
    ("mx", "spf_aligned", "dkim", "dmarc", "independent", "hard_deny", "expected"),
    [
        # MX実在 + From整合SPF + 独立裏付け → confirmed
        (True, True, False, True, 1, False, Confidence.CONFIRMED),
        (True, False, True, False, 2, False, Confidence.CONFIRMED),
        # 独立裏付けが無い → likely
        (True, True, False, False, 0, False, Confidence.LIKELY),
        # 一次証拠は無いが DMARC はある → likely
        (True, False, False, True, 1, False, Confidence.LIKELY),
        # MX はあるが何も無い → unknown
        (True, False, False, False, 1, False, Confidence.UNKNOWN),
        # MX 無し + SPF -all → 意図的な送信禁止。設定漏れではない
        (False, False, False, False, 1, True, Confidence.PARKED),
        # MX 無し + 宣言も無い → unknown
        (False, False, False, False, 1, False, Confidence.UNKNOWN),
        # MX 無しなら DMARC があっても parked/unknown に落ちる
        (False, True, True, True, 5, False, Confidence.UNKNOWN),
    ],
)
def test_classify_confidence(mx, spf_aligned, dkim, dmarc, independent, hard_deny, expected):
    assert classify_confidence(mx, spf_aligned, dkim, dmarc, independent, hard_deny) == expected


def test_classify_role():
    assert classify_role("a.jp", "a.jp", Confidence.CONFIRMED) == DomainRole.PRIMARY
    assert classify_role("b.jp", "a.jp", Confidence.CONFIRMED) == DomainRole.RELATED
    assert classify_role("a.jp", "a.jp", Confidence.PARKED) == DomainRole.PARKED
    assert classify_role("b.jp", None, Confidence.LIKELY) == DomainRole.RELATED


def test_assign_tier_keeps_full_measurement_for_sending_domains():
    """送信していないドメインに DKIM 50セレクタは投げない。作法が悪いし検出されない。"""
    assert assign_tier(Confidence.CONFIRMED) == MeasureTier.A
    assert assign_tier(Confidence.LIKELY) == MeasureTier.A
    assert assign_tier(Confidence.PARKED) == MeasureTier.C
    assert assign_tier(Confidence.UNKNOWN) == MeasureTier.C


def test_evidence_weights_follow_the_documented_priority():
    """DKIM CNAME >= MX > SPF include > 所有権確認TXT。"""
    dkim_only = Probe(domain="a.jp", dkim_found=True)
    mx_only = Probe(domain="a.jp", mx_exists=True)
    spf_only = Probe(domain="a.jp", spf_exists=True)
    assert evidence_count(dkim_only) > evidence_count(mx_only) > evidence_count(spf_only)


def test_probe_spf_deny_helpers():
    hard = Probe(domain="a.jp", spf_exists=True, spf_all_qualifier="-")
    soft = Probe(domain="a.jp", spf_exists=True, spf_all_qualifier="~")
    plus = Probe(domain="a.jp", spf_exists=True, spf_all_qualifier="+")
    assert hard.spf_hard_deny and hard.spf_soft_deny
    assert not soft.spf_hard_deny and soft.spf_soft_deny
    assert not plus.spf_hard_deny and not plus.spf_soft_deny


# -- P3 の通し ---------------------------------------------------------------


def test_p3_classifies_the_seeded_domains(seeded_run):
    _run_p2()
    result = _run_p3()
    assert result["status"] == "success"

    df = domains().set_index("domain")

    # 送信している主ドメイン
    info = df.loc["sample-info.co.jp"]
    assert info["confidence"] == Confidence.CONFIRMED
    assert info["domain_role"] == DomainRole.PRIMARY
    assert info["measure_tier"] == MeasureTier.A
    assert bool(info["mx_exists"]) and bool(info["spf_exists"]) and bool(info["dmarc_exists"])

    # CT から見つかった配信専用の関連ドメイン
    mail = df.loc["sample-info-mail.jp"]
    assert mail["confidence"] == Confidence.CONFIRMED
    assert mail["domain_role"] == DomainRole.RELATED

    # 模範的に固められたパークドメイン
    parked = df.loc["cdn-sample.net"]
    assert parked["confidence"] == Confidence.PARKED
    assert bool(parked["null_mx"]) is True
    assert bool(parked["spf_hard_deny"]) is True
    assert bool(parked["mx_exists"]) is False  # Null MX は MX 実在と見なさない
    assert parked["measure_tier"] == MeasureTier.C

    # MX 無し + -all。設定漏れではなく意図的な送信禁止
    bank = df.loc["sample-bank.co.jp"]
    assert bank["confidence"] == Confidence.PARKED
    assert bool(bank["spf_hard_deny"]) is True

    # SPF redirect で見つかっただけのドメイン。DNS 由来なので独立裏付けにならない
    group = df.loc["sample-motor-group.jp"]
    assert group["confidence"] == Confidence.UNKNOWN
    assert group["measure_tier"] == MeasureTier.C


def test_p3_evidence_is_recorded_for_traceability(seeded_run):
    """なぜこの判定になったかを追跡できること。"""
    import json

    _run_p2()
    _run_p3()
    row = domains().set_index("domain").loc["sample-info.co.jp"]
    evidence = json.loads(row["evidence"])
    types = {e["type"] for e in evidence}
    assert {"mx", "spf", "dmarc", "discovery"} <= types
    assert row["evidence_count"] > 0


def test_p3_breakdown_reports_the_distribution(seeded_run):
    _run_p2()
    result = _run_p3()
    b = result["breakdown"]
    assert b["by_confidence"][Confidence.CONFIRMED] == 3
    assert b["by_confidence"][Confidence.PARKED] == 2
    assert b["by_measure_tier"][MeasureTier.A] == 3
    assert b["null_mx_domains"] == 1
    assert b["spf_hard_deny_domains"] == 3
    assert "entities_with_no_confirmed_domain" in b


def test_p3_failed_probe_is_not_measured(seeded_run):
    """「取れなかった」を「無かった」として下流に渡さない（原則5）。"""
    from mailauth.resolver import DnsAnswer

    failing = dict(ANSWERS)
    failing[("sample-bank.co.jp", "MX")] = DnsAnswer(
        name="sample-bank.co.jp",
        rtype="MX",
        observed=False,
        record_present=None,
        rcode="SERVFAIL",
    )
    _run_p2()
    result = run_p3(run_id=RUN, resolver=StaticResolver(failing))

    row = domains().set_index("domain").loc["sample-bank.co.jp"]
    assert bool(row["is_measured"]) is False
    assert row["exclusion_reason"] == "primary_probe_failed"
    assert result["counts"]["failed"] >= 1
    assert "SERVFAIL" in result["failure_breakdown"]


def test_p3_acceptance_is_reported_not_enforced(seeded_run):
    _run_p2()
    result = _run_p3()
    acc = result["breakdown"]["acceptance"]
    assert "confirmed_rate" in acc
    assert "entities_without_confirmed_rate" in acc
    assert result["status"] == "success"


def test_p3_is_idempotent(seeded_run):
    _run_p2()
    _run_p3()
    path = phase_output(RUN, "p3_domains", "domains.parquet")
    first = path.read_bytes()
    _run_p3()
    assert path.read_bytes() == first


def test_p3_dry_run_writes_nothing(seeded_run):
    _run_p2()
    result = _run_p3(dry_run=True)
    assert result["outputs"] == []
    assert not phase_output(RUN, "p3_domains", "domains.parquet").exists()


# -- 作法 -------------------------------------------------------------------


def test_shuffle_is_reproducible_with_a_seed():
    """同一権威への連続クエリを避けつつ、原則6（冪等）を壊さない。"""
    items = [f"d{i}.jp" for i in range(20)]
    assert shuffled(items, 42) == shuffled(items, 42)
    assert shuffled(items, 42) != items


def test_static_resolver_returns_nodata_not_failure_for_unknown_names():
    """未登録は「レコードが無い」。「取れなかった」ではない（原則5）。"""
    answer = StaticResolver().query("nothing.example", "MX")
    assert answer.observed is True
    assert answer.record_present is False
    assert answer.rcode == "NODATA"


# -- TCP フォールバック（DESIGN.md P4 のステートマシン） ------------------------


def test_truncated_response_falls_back_to_tcp(monkeypatch):
    """UDP応答が truncated なら TCP に切り替える。

    TXT が多いドメインでは 512 バイトを超えるのが普通なので、
    ここを実装しないと大企業の SPF を一切観測できない。
    """
    import dns.flags
    import dns.message
    import dns.rdatatype

    from mailauth import resolver as resolver_mod

    truncated = dns.message.make_response(dns.message.make_query("big.example", "TXT"))
    truncated.flags |= dns.flags.TC

    full = dns.message.make_response(dns.message.make_query("big.example", "TXT"))
    full.answer.append(dns.rrset.from_text("big.example.", 300, "IN", "TXT", '"v=spf1 -all"'))

    calls = {"udp": 0, "tcp": 0}

    def fake_udp(query, where, timeout=None, **kw):
        calls["udp"] += 1
        return truncated

    def fake_tcp(query, where, timeout=None, **kw):
        calls["tcp"] += 1
        return full

    monkeypatch.setattr(resolver_mod.dns.query, "udp", fake_udp)
    monkeypatch.setattr(resolver_mod.dns.query, "tcp", fake_tcp)

    r = resolver_mod.DnsResolver(nameservers=["203.0.113.1"], qps=0)
    answer = r.query("big.example", "TXT")

    assert calls == {"udp": 1, "tcp": 1}
    assert answer.observed is True
    assert answer.record_present is True
    assert answer.values == ["v=spf1 -all"]
    assert r.stats["tcp_fallback"] == 1
    assert r.stats["tcp_failed"] == 0


def test_tcp_failure_is_reported_as_not_observed(monkeypatch):
    """TCP が通らない経路では「取れなかった」と記録する。

    「SPF が無い」と誤読させないことが要点（原則5）。
    """
    import dns.exception
    import dns.flags
    import dns.message

    from mailauth import resolver as resolver_mod

    truncated = dns.message.make_response(dns.message.make_query("big.example", "TXT"))
    truncated.flags |= dns.flags.TC

    monkeypatch.setattr(resolver_mod.dns.query, "udp", lambda *a, **k: truncated)
    monkeypatch.setattr(
        resolver_mod.dns.query,
        "tcp",
        lambda *a, **k: (_ for _ in ()).throw(dns.exception.Timeout()),
    )

    r = resolver_mod.DnsResolver(nameservers=["203.0.113.1"], qps=0)
    answer = r.query("big.example", "TXT")

    assert answer.observed is False
    assert answer.record_present is None  # 「不明」であって「無い」ではない
    assert answer.rcode == "TRUNCATED_TCP_UNAVAILABLE"
    assert "TCP/53" in answer.error
    assert r.stats["tcp_failed"] == 1


def test_TCP_の接続を相手が途中で閉じても_落ちずに不明として返す(monkeypatch):
    """dnspython は、TCP の応答の途中で接続を閉じられると OSError ではなく
    EOFError("EOF") を出す。2026-12-04 の米国の再試行は、これ1件で P2 全体が
    落ちた。**1件の名前のために母集団の候補集めを捨てない。**
    """
    import dns.flags
    import dns.message

    from mailauth import resolver as resolver_mod

    truncated = dns.message.make_response(dns.message.make_query("big.example", "TXT"))
    truncated.flags |= dns.flags.TC

    monkeypatch.setattr(resolver_mod.dns.query, "udp", lambda *a, **k: truncated)
    monkeypatch.setattr(
        resolver_mod.dns.query,
        "tcp",
        lambda *a, **k: (_ for _ in ()).throw(EOFError("EOF")),
    )

    r = resolver_mod.DnsResolver(nameservers=["203.0.113.1"], qps=0)
    answer = r.query("big.example", "TXT")

    assert answer.observed is False
    assert answer.record_present is None
    assert answer.rcode == "TRUNCATED_TCP_UNAVAILABLE"
    assert r.stats["tcp_failed"] == 1


def test_nxdomain_and_nodata_are_observed_not_failures(monkeypatch):
    """NXDOMAIN と NODATA は確定結果。リトライもしない。"""
    import dns.message
    import dns.rcode

    from mailauth import resolver as resolver_mod

    nxdomain = dns.message.make_response(dns.message.make_query("gone.example", "MX"))
    nxdomain.set_rcode(dns.rcode.NXDOMAIN)
    nodata = dns.message.make_response(dns.message.make_query("empty.example", "MX"))

    responses = {"gone.example.": nxdomain, "empty.example.": nodata}
    monkeypatch.setattr(
        resolver_mod.dns.query,
        "udp",
        lambda q, *a, **k: responses[q.question[0].name.to_text()],
    )

    r = resolver_mod.DnsResolver(nameservers=["203.0.113.1"], qps=0, retries=3)
    for name, expected in [("gone.example", "NXDOMAIN"), ("empty.example", "NODATA")]:
        answer = r.query(name, "MX")
        assert answer.observed is True
        assert answer.record_present is False
        assert answer.rcode == expected
    assert r.stats["retries"] == 0  # 確定結果なのでリトライしない
    assert r.stats["failures"] == 0


def test_servfail_is_not_observed(monkeypatch):
    import dns.message
    import dns.rcode

    from mailauth import resolver as resolver_mod

    servfail = dns.message.make_response(dns.message.make_query("broken.example", "MX"))
    servfail.set_rcode(dns.rcode.SERVFAIL)
    monkeypatch.setattr(resolver_mod.dns.query, "udp", lambda *a, **k: servfail)

    answer = resolver_mod.DnsResolver(nameservers=["203.0.113.1"], qps=0).query(
        "broken.example", "MX"
    )
    assert answer.observed is False
    assert answer.record_present is None
    assert answer.rcode == "SERVFAIL"


def test_resolver_caches_repeated_names(monkeypatch):
    """同じ名前を二度引かない。権威DNSへの負荷回避は倫理的義務でもある。"""
    import dns.message

    from mailauth import resolver as resolver_mod

    resp = dns.message.make_response(dns.message.make_query("a.example", "MX"))
    calls = {"n": 0}

    def counted(*a, **k):
        calls["n"] += 1
        return resp

    monkeypatch.setattr(resolver_mod.dns.query, "udp", counted)
    r = resolver_mod.DnsResolver(nameservers=["203.0.113.1"], qps=0)
    r.query("a.example", "MX")
    r.query("A.EXAMPLE.", "MX")  # 大文字・末尾ドットでも同一視する
    assert calls["n"] == 1
    assert r.stats["cache_hits"] == 1


def test_p2_discovered_at_is_derived_from_the_run_not_the_clock(seeded_run):
    """壁時計を埋めると同じ入力でも出力が変わり、原則6（冪等）が壊れる。

    秒境界をまたいでも出力がバイト単位で一致すること。
    """
    import time

    _run_p2()
    path = phase_output(RUN, "p2_candidates", "domain_candidates.parquet")
    first = path.read_bytes()
    time.sleep(1.1)  # 秒境界を確実にまたぐ
    _run_p2()
    assert path.read_bytes() == first

    # discovered_at は run の月initialになっている
    df = candidates()
    stamps = {str(v) for v in df["discovered_at"]}
    assert len(stamps) == 1
    assert stamps.pop().startswith("2026-08-01 00:00:00")


# ===========================================================================
# CT ログのキャッシュは月で区切る
# ===========================================================================


class _CountingCtTransport:
    """crt.sh を叩いた回数を数える。ネットワークには出ない。"""

    def __init__(self, names: list[str]):
        self.calls = 0
        self._names = names

    def handle(self, request):
        import httpx as _httpx

        self.calls += 1
        return _httpx.Response(200, json=[{"name_value": "\n".join(self._names)}])


def _ct_client(tmp_path, month, transport):
    import httpx as _httpx

    from mailauth.ctlog import CrtShClient

    return CrtShClient(
        cache_dir=tmp_path / "crtsh",
        month=month,
        qps=0,
        client=_httpx.Client(transport=_httpx.MockTransport(transport.handle)),
    )


def test_the_ct_cache_is_reused_within_the_same_month(tmp_path):
    """同じ月の再実行はキャッシュを使う（原則6 冪等・crt.sh に再負荷をかけない）。"""
    t = _CountingCtTransport(["mail.example.jp"])
    first = _ct_client(tmp_path, "2026-08", t).search("example.jp")
    second = _ct_client(tmp_path, "2026-08", t).search("example.jp")

    assert t.calls == 1, "同じ月で2回叩いている"
    assert first.from_cache is False
    assert second.from_cache is True
    assert second.cache_month == "2026-08"
    assert second.found == first.found


def test_the_ct_cache_is_not_reused_across_months(tmp_path):
    """**先月の応答を今月の観測として使わない。**

    CT ログは追記されていく。月を跨いで使い回すと、その間に発行された
    証明書が永久に見えず、**候補生成が初月の状態で凍結する。**
    しかも数字が動かないだけなので気付けない。
    """
    t = _CountingCtTransport(["mail.example.jp"])
    _ct_client(tmp_path, "2026-08", t).search("example.jp")
    assert t.calls == 1

    # 翌月に新しい証明書が出たとする
    t._names = ["mail.example.jp", "newbrand.example.net"]
    later = _ct_client(tmp_path, "2026-09", t).search("example.jp")

    assert t.calls == 2, "翌月なのに取り直していない"
    assert later.from_cache is False
    # found は eTLD+1 に畳まれているので newbrand.example.net は example.net になる
    assert "example.net" in later.found, "翌月に出た証明書を拾えていない"


def test_the_ct_cache_records_which_month_it_came_from(tmp_path):
    """payload にも月を書く。ディレクトリを動かしても月が分かるように。"""
    import json as _json

    t = _CountingCtTransport(["mail.example.jp"])
    _ct_client(tmp_path, "2026-08", t).search("example.jp")
    path = tmp_path / "crtsh" / "month=2026-08" / "example.jp.json"
    assert path.is_file(), "月ごとのディレクトリに置かれていない"
    assert _json.loads(path.read_text(encoding="utf-8"))["month"] == "2026-08"


def test_p2_scopes_the_ct_cache_to_the_run(seeded_run):
    """**月次計測の経路では必ず月を渡す。** 渡さないと時系列が凍結する。"""
    from mailauth.manifest import read_manifest
    from mailauth.paths import phase_dir

    _run_p2()
    manifest = read_manifest(phase_dir(RUN, "p2_candidates"))
    ct = manifest["breakdown"]["ct"]
    assert ct["cache_month"] == RUN
    # 当月以外のキャッシュを「今月の観測」として数えていない
    assert ct["stale_cache"] == 0


def test_p2_passes_the_run_id_as_the_cache_month():
    """実装が month を渡していること（注入した ct_source では通らない経路）。"""
    import inspect

    from mailauth.p2_candidates import runner as p2

    source = inspect.getsource(p2.run)
    assert "month=run_id" in source, "CrtShClient に月を渡していない"


# ===========================================================================
# rua 宛先は自社ドメインのときだけ候補にする
# ===========================================================================


def _rua_answers(company: str, rua_domain: str):
    """company の _dmarc が rua_domain 宛のレポートを要求している状態。"""
    from mailauth.resolver import make_answer

    return {
        (company, "TXT"): make_answer(company, "TXT", ["v=spf1 -all"]),
        (f"_dmarc.{company}", "TXT"): make_answer(
            f"_dmarc.{company}",
            "TXT",
            [f"v=DMARC1; p=none; rua=mailto:abc123@{rua_domain}"],
        ),
    }


def test_a_third_party_rua_target_is_not_a_candidate(seeded_run):
    """**他社のドメインをその企業の送信ドメインとして公開しない。**

    「example の rua が vendor.jp を指している」が示すのは「vendor.jp が
    example のレポートを受け取る」ことだけで、example が vendor.jp を
    所有している証拠にはならない。

    実測（2026-08）では securemx.jp が keyence.co.jp のドメインとして
    confidence=likely まで通っていた。レポート処理サービス自身が
    MX/SPF/DMARC を持っているため、ドメイン単体の実証では見分けが付かない。
    """
    from mailauth.resolver import StaticResolver

    answers = _rua_answers("sample-info.co.jp", "reports.vendor-example.jp")
    result = run_p2(run_id=RUN, resolver=StaticResolver(answers), ct_source=CT)

    assert "vendor-example.jp" not in set(candidates()["domain"])
    targets = result["breakdown"]["unaligned_rua_targets"]
    assert "vendor-example.jp" in targets
    assert "sample-info.co.jp" in targets["vendor-example.jp"]
    assert any(w["code"] == "UNALIGNED_RUA_TARGET" for w in result["warnings"])


def test_a_self_addressed_rua_target_is_still_a_candidate(seeded_run):
    """自社ドメイン宛の rua は候補にする（仕様どおり）。"""
    from mailauth.resolver import StaticResolver

    answers = _rua_answers("sample-info.co.jp", "dmarc.sample-info.co.jp")
    result = run_p2(run_id=RUN, resolver=StaticResolver(answers), ct_source=CT)

    rows = candidates()
    rua = rows[rows["discovery_method"] == "dmarc_rua"]
    assert "sample-info.co.jp" in set(rua["domain"])
    assert result["breakdown"]["unaligned_rua_targets"] == {}


def test_a_known_vendor_is_counted_but_not_added(seeded_run):
    """辞書にあるベンダーは候補にせず、P6 の材料として件数だけ残す。"""
    from mailauth.resolver import StaticResolver

    answers = _rua_answers("sample-info.co.jp", "rua.powerdmarc.com")
    result = run_p2(run_id=RUN, resolver=StaticResolver(answers), ct_source=CT)

    assert "powerdmarc.com" not in set(candidates()["domain"])
    assert result["breakdown"]["dmarc_report_vendors"].get("PowerDMARC") == 1
    # 辞書で判別できたものは同定の作業リストに出さない
    assert "powerdmarc.com" not in result["breakdown"]["unaligned_rua_targets"]


def test_a_dns_only_domain_shared_by_two_entities_is_dropped(seeded_run):
    """**同じ基盤を複数社が指していたら、その全社の所有ではない。**

    ESP の redirect 先のように、DNS から辿っただけの経路で複数社に
    共用されているドメインは他社の基盤である。辞書に無くても落とせる。
    """
    from mailauth.resolver import StaticResolver, make_answer

    shared = "esp-example.net"
    answers = {}
    for company in ("sample-info.co.jp", "sample-motor.co.jp"):
        answers[(company, "TXT")] = make_answer(company, "TXT", [f"v=spf1 redirect=_spf.{shared}"])
    result = run_p2(run_id=RUN, resolver=StaticResolver(answers), ct_source=CT)

    assert shared not in set(candidates()["domain"])
    dropped = result["breakdown"]["shared_rua_dropped"]
    assert shared in dropped
    assert len(dropped[shared]) == 2
    assert any(w["code"] == "SHARED_RUA_DOMAIN_DROPPED" for w in result["warnings"])


def test_a_shared_domain_with_ownership_evidence_is_kept(seeded_run):
    """official_url の裏付けがあるドメインは残す。本物のグループ共用がある。"""
    from mailauth.resolver import StaticResolver, make_answer

    # 2社の redirect 先が、1社目の公式ドメインそのものだった場合
    answers = {
        ("sample-motor.co.jp", "TXT"): make_answer(
            "sample-motor.co.jp", "TXT", ["v=spf1 redirect=_spf.sample-info.co.jp"]
        ),
    }
    run_p2(run_id=RUN, resolver=StaticResolver(answers), ct_source=CT)
    rows = candidates()
    methods = set(rows[rows["domain"] == "sample-info.co.jp"]["discovery_method"])
    # official_url の裏付けがあるので落ちない
    assert "official_url" in methods


def test_the_docstring_rule_matches_the_implementation():
    """仕様に「自社ドメインなら」と書いたなら、実装がそれを確かめること。

    キャッシュの月スコープと同じで、**書いてあるのに実装が伴っていない**のが
    この種のバグの入り口だった。
    """
    import inspect

    from mailauth.p2_candidates import runner as p2

    assert "rua 宛先が自社ドメインなら候補に" in (p2.__doc__ or "")
    source = inspect.getsource(p2._discover_from_dns)
    assert "etld_plus_one(domain) != etld_plus_one(apex)" in source


def test_塊を跨いで同じ起点ドメインを二度取りにいかない(seeded_run, monkeypatch):
    """持株会社などで**別の企業が同じ起点ドメインを持つ**ことがある。

    先回り取得は塊ごとに重複を落とすので、同じ起点が別の塊に分かれると
    2度取りにいってしまう。キャッシュには当たるが、**進捗の分母が
    全体の重複排除後の件数なので、表示が 100% を超える。**
    「あと何割か」を見るために出しているものが、まず信用できなくなる。
    """
    from mailauth.p2_candidates import runner as p2

    # 3社とも同じ起点にして、塊を1社ずつに割る
    df = pd.read_parquet(seeded_run)
    df["official_domain"] = "sample-info.co.jp"
    pq.write_table(
        pa.Table.from_pandas(df, schema=ENTITY_ARROW_SCHEMA, preserve_index=False),
        seeded_run,
        compression="zstd",
    )
    monkeypatch.setattr(p2, "PREFETCH_CHUNK", 1)

    ct = StaticCtSource({"sample-info.co.jp": ["sample-info.co.jp"]})
    result = run_p2(run_id=RUN, resolver=StaticResolver(ANSWERS), ct_source=ct)

    assert ct.calls == ["sample-info.co.jp"], f"同じ起点を{len(ct.calls)}回取りにいった"
    # 3社とも候補は付く（取得結果を塊を跨いで持ち越している）
    assert result["breakdown"]["ct"]["searched"] == len(df)


def test_中央値の警告が原因を指す():
    """**原因が分かっている警告は、原因の方を指す。**

    起点となる公式サイトが取れなかった企業は候補ゼロになり、中央値を
    押し下げる。症状（中央値が低い）だけを毎月出しても、読み手は次に
    何をすればよいか分からない。
    """
    from mailauth.manifest import RunManifest
    from mailauth.p2_candidates.runner import _check_acceptance

    cfg = {"acceptance": {"p2": {"median_per_entity_min": 1, "median_per_entity_max": 5}}}
    pct = {"p50": 0, "p90": 2, "max": 9, "mean": 0.5}

    import tempfile
    from pathlib import Path as _P

    with tempfile.TemporaryDirectory() as tmp:
        with RunManifest(run_id="2026-08", phase="p2_candidates", out_dir=_P(tmp)) as m:
            _check_acceptance(cfg, pct, zero=1826, entities=3818, manifest=m)
        msg = next(
            w["message"]
            for w in m.to_dict()["warnings"]
            if w["code"] == "ACCEPTANCE_MEDIAN_OUT_OF_RANGE"
        )
    assert "候補ゼロ" in msg, "症状だけを言って原因を指していない"
    assert "1826" in msg


def test_原因でないときは原因を言わない():
    """**候補ゼロが少ないのに「それが原因」と言わない。**"""
    from mailauth.manifest import RunManifest
    from mailauth.p2_candidates.runner import _check_acceptance

    cfg = {"acceptance": {"p2": {"median_per_entity_min": 1, "median_per_entity_max": 5}}}
    pct = {"p50": 9, "p90": 40, "max": 99, "mean": 12.0}  # 上振れ

    import tempfile
    from pathlib import Path as _P

    with tempfile.TemporaryDirectory() as tmp:
        with RunManifest(run_id="2026-08", phase="p2_candidates", out_dir=_P(tmp)) as m:
            _check_acceptance(cfg, pct, zero=10, entities=3818, manifest=m)
        msg = next(
            w["message"]
            for w in m.to_dict()["warnings"]
            if w["code"] == "ACCEPTANCE_MEDIAN_OUT_OF_RANGE"
        )
    assert "候補ゼロ" not in msg, "関係のない原因を挙げている"


class _MixedCtSource:
    """キャッシュ命中・取得成功・取得失敗が混ざった CT 取得を模す。

    **失敗はキャッシュ命中では起きない。** 進捗の行に分母が出ているか
    どうかを見るための道具なので、3種類が必ず1件ずつ出るようにする。
    """

    def __init__(self) -> None:
        self.calls: list[str] = []

    def search(self, domain: str):
        from mailauth.ctlog import CtResult

        self.calls.append(domain)
        if domain == "sample-info.co.jp":
            return CtResult(domain=domain, found=[domain], from_cache=True, cache_month=RUN)
        if domain == "sample-motor.co.jp":
            return CtResult(domain=domain, found=[], error="timed out", error_kind="timeout")
        return CtResult(domain=domain, found=[domain], raw_names=1)

    def prefetch(self, domains, *, on_result=None):
        from mailauth.ctlog import _serial_prefetch

        return _serial_prefetch(self.search, domains, on_result)


def _ct_progress_lines(seeded_run, capsys) -> list[str]:
    run_p2(
        run_id=RUN,
        resolver=StaticResolver(ANSWERS),
        ct_source=_MixedCtSource(),
    )
    return [ln for ln in capsys.readouterr().err.splitlines() if "P2 CT取得" in ln]


def test_ct進捗が失敗の分母を同じ行に出す(seeded_run, capsys):
    """**失敗率の分母は処理件数ではない。**

    失敗はキャッシュ命中では起きないので、分母は「実際に取りにいった件数」
    である。同じ行に並べておかないと、読み手は手近にある処理件数で割る ──
    2026-09 の run 9 で実際にそう読み違えた（419/1861 = 22.5% と読んだが、
    正しくは 419/722 = 58%）。
    """
    lines = _ct_progress_lines(seeded_run, capsys)
    assert lines, "CT取得の進捗が1行も出ていない"
    last = lines[-1]
    assert "失敗=" in last
    assert "取得=" in last, f"失敗の分母が同じ行に無い: {last}"


def test_ct進捗の取得件数はキャッシュ命中を数えない(seeded_run, capsys):
    """**キャッシュ命中を「取得」に数えると分母が膨らみ、失敗率が薄まる。**"""
    lines = _ct_progress_lines(seeded_run, capsys)
    last = lines[-1]
    fields = dict(
        part.split("=", 1) for part in last.split("（")[-1].rstrip("）").split() if "=" in part
    )
    got = int(fields["取得"])
    cached = int(fields["キャッシュ"])
    failed = int(fields["失敗"])
    assert cached == 1, f"キャッシュ命中が1件のはず: {last}"
    assert got == 2, f"取得はキャッシュ命中を除いた件数のはず: {last}"
    assert failed == 1, last
    # **この行だけで失敗率が出せること。** 出せないなら分母を出した意味がない
    assert 0 < failed / got <= 1


class _DownCtSource:
    """相手が落ちていることを申告する CT ソース。"""

    upstream_down = "crt.sh に 20 本投げて1本も成功していない（http=20）"

    def search(self, domain: str):
        from mailauth.ctlog import CtResult

        return CtResult(
            domain=domain,
            error="crt.sh が応答していないため取りにいっていない",
            error_kind="upstream_down",
            attempts=0,
        )

    def prefetch(self, domains, *, on_result=None):
        from mailauth.ctlog import _serial_prefetch

        return _serial_prefetch(self.search, domains, on_result)

    def response_stats(self):
        return {"requests": 20, "errors_by_kind": {"http": 20}, "upstream_down": self.upstream_down}


def test_相手が落ちていた月をそう記録する(seeded_run):
    """**「候補が少ない月」と「CT が使えなかった月」を混ぜない**（原則5）。

    2026-09-24 に crt.sh はトップページごと 502 を返していた。この区別が
    無いと、その月の結果が「そういう分布だった」として残る。
    """
    out = run_p2(run_id=RUN, resolver=StaticResolver(ANSWERS), ct_source=_DownCtSource())
    codes = [w["code"] for w in out["warnings"]]
    assert "CT_UPSTREAM_UNAVAILABLE" in codes, codes
    msg = next(w["message"] for w in out["warnings"] if w["code"] == "CT_UPSTREAM_UNAVAILABLE")
    # **次の一手が書いてあること。** 症状だけでは読み手が動けない
    assert "流し直す" in msg


def test_落ちていなければその警告は出さない(seeded_run):
    """**当てはまらない説明を添えない。** 添えると次から読まれなくなる。"""
    out = _run_p2()
    codes = [w["code"] for w in out["warnings"]]
    assert "CT_UPSTREAM_UNAVAILABLE" not in codes, codes


# ===========================================================================
# サブドメインを捨てない（BACKLOG 14）
# ===========================================================================

#: avex と同じ形。apex の rua が自社サブドメインを指していて、そちらが
#: **自分の MX と自分の DMARC を持っている。**
#:
#:     avex.co.jp            MX  aspmx.l.google.com ほか
#:     _dmarc.avex.co.jp     rua=mailto:...@av.avex.co.jp
#:     av.avex.co.jp         MX  aspmx.l.google.com ほか（自分の MX）
#:     _dmarc.av.avex.co.jp  v=DMARC1; p=none（自分の DMARC）
SUBDOMAIN_ANSWERS = {
    **ANSWERS,
    ("sample-info.co.jp", "TXT"): make_answer(
        "sample-info.co.jp",
        "TXT",
        ["v=spf1 include:_spf2.sample-info.co.jp include:spf.protection.outlook.com -all"],
    ),
    ("_dmarc.sample-info.co.jp", "TXT"): make_answer(
        "_dmarc.sample-info.co.jp",
        "TXT",
        ["v=DMARC1; p=reject; sp=none; rua=mailto:agg@mail.sample-info.co.jp"],
    ),
    # 実際のメールはここにある。自分の MX と自分の DMARC を持つ
    ("mail.sample-info.co.jp", "MX"): make_answer(
        "mail.sample-info.co.jp", "MX", ["aspmx.l.google.com."]
    ),
    ("_dmarc.mail.sample-info.co.jp", "TXT"): make_answer(
        "_dmarc.mail.sample-info.co.jp", "TXT", ["v=DMARC1; p=none"]
    ),
    # SPF を自社サブドメインに分割している。MX は無いが DMARC も無い
    # （＝メールドメインではない）ので P3 が落とす
    ("_spf2.sample-info.co.jp", "TXT"): make_answer(
        "_spf2.sample-info.co.jp", "TXT", ["v=spf1 ip4:192.0.2.0/24 -all"]
    ),
}


def _run_subdomain_p2():
    return run_p2(run_id=RUN, resolver=StaticResolver(SUBDOMAIN_ANSWERS), ct_source=CT)


def test_p2_keeps_a_subdomain_that_the_rua_points_at(seeded_run):
    """**見つけたものを捨てない。** apex に丸めて消していた（BACKLOG 14）。

    候補としては元から見つかっていた。`etld_plus_one()` が apex に丸めて
    いただけである ── 直すのに新しい問い合わせは要らない。
    """
    _run_subdomain_p2()
    df = candidates()
    rows = df[df["domain"] == "mail.sample-info.co.jp"]
    assert len(rows) == 1, sorted(df["domain"])
    assert rows.iloc[0]["discovery_method"] == "dmarc_rua"
    assert bool(rows.iloc[0]["is_apex"]) is False

    # **apex は消えていない。** 差し替えると分母が動き、前月と比べられなくなる
    apex = df[df["domain"] == "sample-info.co.jp"]
    assert len(apex) >= 1
    assert all(bool(v) for v in apex["is_apex"])


def test_p2_keeps_a_subdomain_from_spf_include(seeded_run):
    """`include:` が自社サブドメインを指す形。**問い合わせは増えない。**"""
    _run_subdomain_p2()
    df = candidates()
    rows = df[df["domain"] == "_spf2.sample-info.co.jp"]
    assert len(rows) == 1, sorted(df["domain"])
    assert rows.iloc[0]["discovery_method"] == "spf_include"
    assert bool(rows.iloc[0]["is_apex"]) is False


def test_p2_does_not_keep_a_third_party_subdomain_from_include(seeded_run):
    """**他社を指す include は所有の証拠にならない。**

    `include:spf.protection.outlook.com` が示すのはその基盤を使っている
    ことだけで、そのサブドメインを測るとマイクロソフトの設定を
    その企業の評価として公開することになる。
    """
    _run_subdomain_p2()
    names = set(candidates()["domain"])
    assert "spf.protection.outlook.com" not in names
    # **apex ですら候補にしない。** `include:` は所有を示さないので、
    # `etld_plus_one("spf.protection.outlook.com")` も候補に入れない
    assert "outlook.com" not in names


def test_p3_measures_a_subdomain_that_has_its_own_mx(seeded_run):
    """自分の MX を持つサブドメインは測る。**apex とは別の行になる。**"""
    _run_subdomain_p2()
    run_p3(run_id=RUN, resolver=StaticResolver(SUBDOMAIN_ANSWERS))
    df = domains()
    row = df[df["domain"] == "mail.sample-info.co.jp"].iloc[0]
    assert bool(row["is_apex"]) is False
    assert bool(row["mx_exists"]) is True
    assert bool(row["is_measured"]) is True


def test_p3_drops_a_subdomain_with_no_mail_of_its_own(seeded_run):
    """MX も `_dmarc` も無いサブドメインは測らない。**理由を残して外す。**

    落としてしまうと、翌月に同じ名前をまた拾って同じ判断をし直すことになる。
    """
    _run_subdomain_p2()
    run_p3(run_id=RUN, resolver=StaticResolver(SUBDOMAIN_ANSWERS))
    df = domains()
    row = df[df["domain"] == "_spf2.sample-info.co.jp"].iloc[0]
    assert bool(row["is_measured"]) is False
    assert row["exclusion_reason"] == "subdomain_without_own_mail"


def test_p3_counts_apex_and_subdomains_apart(seeded_run):
    """受け入れ基準の分布に**サブドメインを混ぜない。**

    混ぜると confirmed 率の意味が月ごとに変わり、前月と比べられなくなる。
    """
    _run_subdomain_p2()
    # よく使われる名前（BACKLOG 33）で足した分は、この固定データでは MX も
    # _dmarc も無いので「自分のメールが無い」側に入る
    methods = candidates().groupby("domain")["discovery_method"].apply(set)
    common = int(sum(1 for ms in methods if ms == {"common_label"}))
    out = run_p3(run_id=RUN, resolver=StaticResolver(SUBDOMAIN_ANSWERS))
    b = out["breakdown"]
    assert b["subdomains"] == 2 + common
    assert b["subdomains_measured"] == 1
    assert b["subdomains_without_own_mail"] == 1 + common
    assert b["apex_domains"] == sum(b["by_confidence"].values())


def test_subdomains_can_be_switched_off(seeded_run, tmp_path):
    """**設定は外に出す**（原則7）。切れば従来どおり apex に丸まる。"""
    import yaml

    from mailauth.paths import config_path

    cfg = yaml.safe_load(config_path("configs/candidates.yaml").read_text(encoding="utf-8"))
    cfg["subdomains"]["enabled"] = False
    path = tmp_path / "candidates-no-sub.yaml"
    path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")

    run_p2(
        run_id=RUN,
        resolver=StaticResolver(SUBDOMAIN_ANSWERS),
        ct_source=CT,
        config=str(path),
    )
    df = candidates()
    assert "mail.sample-info.co.jp" not in set(df["domain"])
    assert all(bool(v) for v in df["is_apex"])


# ===========================================================================
# 起点が無い企業を候補ゼロにしない（BACKLOG 15）
# ===========================================================================


def test_org_search_keeps_only_the_exact_organization():
    """**`?O=` はあいまい一致で他社を返す。**

    実測（2026-09-29、`O=Toyota Motor Corporation`）では1万件中
    6,721 件が `Toyota Motor Credit Corporation`（別会社）、385 件が
    `Toyota Motor Corporation Australia Limited` だった。そのまま
    候補にすると、**他社のドメインをその企業のものとして測る。**
    """
    from mailauth.ctlog import _extract_org

    rows = [
        {"name_value": "Toyota Motor Corporation", "common_name": "www.toyota.co.jp"},
        # 大文字・空白の揺れは同じ会社
        {"name_value": "TOYOTA MOTOR CORPORATION", "common_name": "*.toyotatimes.jp"},
        {"name_value": "Toyota  Motor Corporation", "common_name": "www.nettam.jp"},
        # 別会社。**ここを通すのがこの経路で一番まずい**
        {"name_value": "Toyota Motor Credit Corporation", "common_name": "x.tfscloudapps.com"},
        {
            "name_value": "Toyota Motor Corporation Australia Limited",
            "common_name": "www.toyota.com.au",
        },
        {"name_value": "KAGAWA TOYOTA Motor Corporation", "common_name": "www.kagawa.example"},
    ]
    result = _extract_org("org=x", "Toyota Motor Corporation", rows)
    assert result.found == ["nettam.jp", "toyota.co.jp", "toyotatimes.jp"]


def test_org_normalization_does_not_drop_the_legal_suffix():
    """法人格の語を落とすと**別会社との距離が縮む方向にしか働かない。**"""
    from mailauth.ctlog import normalize_org

    assert normalize_org("TOYOTA  MOTOR CORPORATION") == normalize_org("Toyota Motor Corporation")
    assert normalize_org("Toyota Motor Corporation") != normalize_org(
        "Toyota Motor Corporation Australia Limited"
    )
    assert normalize_org("Sample Inc.") != normalize_org("Sample")


def test_org_search_says_so_when_crtsh_truncated_without_a_match():
    """上限に当たって完全一致が0件。**「証明書が無い」ではない**（原則5）。"""
    from mailauth.ctlog import CRTSH_ROW_LIMIT, _extract_org

    rows = [{"name_value": "Other Corp", "common_name": "x.example"}] * CRTSH_ROW_LIMIT
    result = _extract_org("org=x", "Wanted Inc.", rows)
    assert result.found == []
    assert result.error_kind == "org_truncated"


def test_org_search_with_a_real_match_is_not_flagged_as_truncated():
    """**当てはまらない説明を添えない。** 添えると次から読まれなくなる。"""
    from mailauth.ctlog import CRTSH_ROW_LIMIT, _extract_org

    rows = [{"name_value": "Other Corp", "common_name": "x.example"}] * (CRTSH_ROW_LIMIT - 1)
    rows.append({"name_value": "Wanted Inc.", "common_name": "www.wanted.co.jp"})
    result = _extract_org("org=x", "Wanted Inc.", rows)
    assert result.found == ["wanted.co.jp"]
    assert result.error_kind is None


def test_p2_recovers_an_entity_that_has_no_starting_domain(seeded_run, monkeypatch):
    """**起点が無い企業を候補ゼロのままにしない。**

    2026-09 の国内計測では 628 社が起点を持たず、率の分母から外れていた。
    メールが無いのではなく、ドメインを見つけられていない。
    """
    import pandas as pd

    path = phase_output(RUN, "p1_population", "entities.parquet")
    df = pd.read_parquet(path)
    # 1社だけ起点を落とし、英字名を与える（EDINET の「提出者名（英字）」相当）
    target = "jp:3234567890123"
    df.loc[df["entity_id"] == target, "official_domain"] = None
    df.loc[df["entity_id"] == target, "official_url"] = None
    df.loc[df["entity_id"] == target, "name_en"] = "Sample Bank, Inc."
    pq.write_table(
        pa.Table.from_pandas(df, schema=ENTITY_ARROW_SCHEMA, preserve_index=False),
        path,
        compression="zstd",
    )

    ct = StaticCtSource(
        {"sample-info.co.jp": ["sample-info.co.jp"]},
        orgs={"Sample Bank, Inc.": ["sample-bank.co.jp"]},
    )
    out = run_p2(run_id=RUN, resolver=StaticResolver(ANSWERS), ct_source=ct)

    df = candidates()
    rows = df[(df["entity_id"] == target) & (df["discovery_method"] == "ct_org")]
    assert len(rows) == 1, sorted(df[df["entity_id"] == target]["domain"])
    assert rows.iloc[0]["domain"] == "sample-bank.co.jp"
    assert "Sample Bank, Inc." in ct.org_calls

    # fixture は17社あり、起点を持つのは SEED_DOMAINS の3社だけ。
    # **起点の無い社は全部引く**ので、件数はそれに合わせて見る
    stats = out["breakdown"]["ct_org"]
    assert stats["searched"] == len(ct.org_calls)
    assert stats["entities_recovered"] == 1
    assert stats["domains"] == 1
    # 当たらなかった社は「見つからなかった」として数える。黙って消さない
    assert stats["nothing_found"] == stats["searched"] - 1


def test_p2_does_not_use_org_search_when_a_starting_domain_exists(seeded_run):
    """**起点があるなら組織名では引かない。** crt.sh への本数を増やさない。

    ドメイン検索のほうが確実なので、組織名は起点が取れなかった社だけに使う。
    """
    import pandas as pd

    entities = pd.read_parquet(phase_output(RUN, "p1_population", "entities.parquet"))
    seeded_names = {
        str(r["name_en"] or r["name"])
        for _, r in entities.iterrows()
        if str(r["entity_id"]) in SEED_DOMAINS
    }
    assert seeded_names, "起点を持つ社が居ない。検査の前提が崩れている"

    ct = StaticCtSource(dict(CT.mapping), orgs={n: ["x.example"] for n in seeded_names})
    out = run_p2(run_id=RUN, resolver=StaticResolver(ANSWERS), ct_source=ct)

    # 起点を持つ3社は**一度も組織名で引かれていない**
    assert not (seeded_names & set(ct.org_calls)), sorted(ct.org_calls)
    assert out["breakdown"]["ct_org"]["searched"] == len(entities) - len(SEED_DOMAINS)
    assert "x.example" not in set(candidates()["domain"])


def test_p2_does_not_reach_crtsh_when_offline(seeded_run, monkeypatch):
    """**`MAILAUTH_OFFLINE` は外部 API 全体の約束である。**

    P2 はこれを見ておらず、crt.sh だけ例外になっていた。起点ドメインの
    無い企業を組織名で引くようにするまで、seed が無ければ CT を呼ばない
    という偶然で表に出ていなかった。

    引かなかったことは warning に残す ── **「証明書が無かった」ではなく
    「引いていない」**（原則5）。
    """
    monkeypatch.setenv("MAILAUTH_OFFLINE", "1")
    # ct_source を渡さない。**本物が組み立てられる経路**を通す
    out = run_p2(run_id=RUN, resolver=StaticResolver(ANSWERS))
    assert out["status"] in ("success", "partial"), out
    codes = [w["code"] for w in out["warnings"]]
    assert "CT_SKIPPED_OFFLINE" in codes, codes


def test_offline_is_not_set_by_a_falsy_value(monkeypatch):
    """`MAILAUTH_OFFLINE=0` を「立っている」と読むと、黙って引かなくなる。"""
    from mailauth.config import offline_from_env

    for value in ("", "0", "false", "no", "off", "OFF"):
        monkeypatch.setenv("MAILAUTH_OFFLINE", value)
        assert offline_from_env() is False, value
    for value in ("1", "true", "yes"):
        monkeypatch.setenv("MAILAUTH_OFFLINE", value)
        assert offline_from_env() is True, value


def test_この調子では終わらないと分かったら止める(seeded_run, tmp_path, monkeypatch):
    """**自分が出している見込みを、自分で使う。**

    2026-09-30 の米国計測は、画面に「この調子なら残り 27時間01分」と
    5時間にわたって出し続けたまま、330分の上限で落とされた。
    落とされ方が悪い ── P2 の manifest が書かれないので、**どこまで
    進んだのかも、なぜ遅かったのかも残らない。**
    """
    import yaml

    import mailauth.p2_candidates.runner as p2r
    from mailauth.paths import config_path

    # **塊を小さくする。** fixture の17社が1つの塊に収まると、塊の切れ目は
    # 全部終わった後にしか来ない。最初そのまま書いて、「残り0社でやめた」
    # という**直すべきバグのおかげで通っていた**
    monkeypatch.setattr(p2r, "PREFETCH_CHUNK", 4)

    cfg = yaml.safe_load(config_path("configs/candidates.yaml").read_text(encoding="utf-8"))
    # 1社でも超えるように、持ち時間をほぼ 0 にする
    cfg["limits"]["max_phase_minutes"] = 0.0001
    cfg["limits"]["budget_check_after_fraction"] = 0.0
    path = tmp_path / "candidates-tight.yaml"
    path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")

    out = run_p2(
        run_id=RUN,
        resolver=StaticResolver(ANSWERS),
        ct_source=CT,
        config=str(path),
    )
    codes = [w["code"] for w in out["warnings"]]
    assert "PHASE_BUDGET_EXCEEDED" in codes, codes

    msg = next(w["message"] for w in out["warnings"] if w["code"] == "PHASE_BUDGET_EXCEEDED")
    # **「候補ゼロ」と読ませない。** ここを落とすと、短く終わった月が
    # 「そういう分布だった」として残る（原則5）
    assert "まだ測っていない" in msg, msg
    # **次の一手が書いてあること**
    assert "流し直す" in msg, msg

    # **本当に途中でやめていること。** 残りが 0 なら、この検査は何も見ていない
    left = next(w["count"] for w in out["warnings"] if w["code"] == "PHASE_BUDGET_EXCEEDED")
    assert left > 0, "残り0社で『やめた』と言っている"

    # 途中までの候補は書かれている。**捨てない**
    df = candidates()
    assert len(df) > 0


def test_持ち時間に収まるなら止めない(seeded_run):
    """**当てはまらない説明を添えない。** 添えると次から読まれなくなる。"""
    out = _run_p2()
    codes = [w["code"] for w in out["warnings"]]
    assert "PHASE_BUDGET_EXCEEDED" not in codes, codes


def test_持ち時間の既定が入っていること():
    """**既定を 0 にすると、この歯止めが黙って外れる。**

    検査は自前の設定を書くので、配っている既定値を誰も見ていなかった
    （`max_phase_minutes: 0` に戻しても検査が全部通った）。
    """
    import yaml

    from mailauth.paths import config_path

    cfg = yaml.safe_load(config_path("configs/candidates.yaml").read_text(encoding="utf-8"))
    budget = cfg["limits"].get("max_phase_minutes")
    assert budget, "max_phase_minutes が未設定か 0。見込みで止める歯止めが効かない"
    # Actions の持ち時間は 330 分。P3〜P8 のぶんを残すこと
    assert budget < 330, f"持ち時間 330 分に対して {budget} 分は余白が無い"


def test_小さい標本の見込みでは止めない(seeded_run, tmp_path, monkeypatch):
    """**見込みを信じるのは、ある程度進んでから。**

    2026-10-13 に、64/3,816 社（1.7%）の時点の見込みで止めた。
    最初の塊はキャッシュに無い分が固まって遅く出やすく、1.7% の標本で
    残り 98% を決めるのは早すぎる。
    """
    import yaml

    import mailauth.p2_candidates.runner as p2r
    from mailauth.paths import config_path

    # **塊を小さくする。** 塊が1つだと切れ目は全部済んだ後にしか来ず、
    # 「全部済んでいたら止めない」の方で通ってしまう（実際にそうなって、
    # 最小標本の規則を外しても素通りした）
    monkeypatch.setattr(p2r, "PREFETCH_CHUNK", 4)

    cfg = yaml.safe_load(config_path("configs/candidates.yaml").read_text(encoding="utf-8"))
    cfg["limits"]["max_phase_minutes"] = 0.0001  # 見込みは必ず超える
    cfg["limits"]["budget_check_after_fraction"] = 1.0  # だが全部済むまで信じない
    path = tmp_path / "candidates-patient.yaml"
    path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")

    out = run_p2(run_id=RUN, resolver=StaticResolver(ANSWERS), ct_source=CT, config=str(path))
    codes = [w["code"] for w in out["warnings"]]
    # 全部済んでいるので「残り0社でやめた」とも言わない
    assert "PHASE_BUDGET_EXCEEDED" not in codes, codes


def test_途中でやめた_run_から_gold_を作らない(seeded_run):
    """**途中でやめた P2 の後ろで gold を作ると、それがそのまま公開される。**

    2026-10-13、P2 が 64 社でやめたあと、P3〜P8 が残った 50 ドメインで
    9月の国内データを作り直し、**3,198 ドメインの公開を 50 ドメインで
    上書きした。** P2 は「まだ測っていない」と正しく書いていたが、
    後ろの工程は誰もそれを読んでいなかった。
    """
    import json

    from mailauth.manifest import MANIFEST_FILENAME
    from mailauth.p7_aggregate import TruncatedRunError
    from mailauth.p7_aggregate import run as run_p7
    from mailauth.p7_aggregate.runner import truncated_by
    from mailauth.paths import phase_dir

    _run_p2()
    # 途中でやめていない P2 なら、止めない
    assert truncated_by(RUN) is None

    # 途中でやめた P2 の manifest を作る
    path = phase_dir(RUN, "p2_candidates") / MANIFEST_FILENAME
    data = json.loads(path.read_text(encoding="utf-8"))
    data["warnings"].append({"code": "PHASE_BUDGET_EXCEEDED", "message": "x"})
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    assert truncated_by(RUN) == "PHASE_BUDGET_EXCEEDED"
    with pytest.raises(TruncatedRunError, match="gold を作らない"):
        run_p7(run_id=RUN)


def test_候補総数の上限で打ち切った_run_からも_gold_を作らない(seeded_run):
    """`CANDIDATE_LIMIT_REACHED` も「処理していない企業が残っている」。同じ扱い。"""
    import json

    from mailauth.manifest import MANIFEST_FILENAME
    from mailauth.p7_aggregate.runner import truncated_by
    from mailauth.paths import phase_dir

    _run_p2()
    path = phase_dir(RUN, "p2_candidates") / MANIFEST_FILENAME
    data = json.loads(path.read_text(encoding="utf-8"))
    data["warnings"].append({"code": "CANDIDATE_LIMIT_REACHED", "message": "x"})
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert truncated_by(RUN) == "CANDIDATE_LIMIT_REACHED"


def test_引けなかった理由の見本を残す(monkeypatch):
    """**件数だけでは直し方が決まらない。**

    2026-10 の米国計測で P2/P3 の約1割が `ERROR` で落ちたが、何のエラーかが
    manifest に残っていなかった。
    """
    import dns.exception

    from mailauth import resolver as resolver_mod

    def broken(*a, **k):
        raise dns.exception.FormError("DNS message is malformed")

    monkeypatch.setattr(resolver_mod.dns.query, "udp", broken)
    monkeypatch.setattr(resolver_mod.time, "sleep", lambda s: None)
    r = resolver_mod.DnsResolver(nameservers=["203.0.113.1"], qps=0, retries=1)
    for i in range(resolver_mod.ERROR_SAMPLES + 3):
        assert r.query(f"n{i}.example", "MX").rcode == "ERROR"
    assert r.error_samples == ["ERROR: FormError: DNS message is malformed"], (
        "同じ文言は1件にまとめる"
    )


def test_P2_P3_は_P4_と同じ公開リゾルバを使う():
    """**システム既定のリゾルバに任せない。**

    GitHub Actions のランナーでは手元の中継になり、2026-10 の米国計測で
    P3 の1,646ドメインが `ERROR` で引けず、分母から消えた。同じ実行で
    公開リゾルバを使う P4 は失敗0だった。
    """
    from mailauth.config import load_measure_config, load_yaml

    candidates = load_yaml("configs/candidates.yaml")["resolver"]["nameservers"]
    measure = load_measure_config()["resolver"]["upstream"]
    assert candidates, "空だとシステム既定のリゾルバになる"
    assert [str(x) for x in candidates] == [str(x) for x in measure]


def test_P2_P3_の記録に引けなかった理由が載る(seeded_run, monkeypatch):
    import dns.exception

    from mailauth import resolver as resolver_mod

    def broken(*a, **k):
        raise dns.exception.FormError("DNS message is malformed")

    monkeypatch.setattr(resolver_mod.dns.query, "udp", broken)
    monkeypatch.setattr(resolver_mod.time, "sleep", lambda s: None)
    r = resolver_mod.DnsResolver(nameservers=["203.0.113.1"], qps=0, retries=0)
    p2 = run_p2(run_id=RUN, resolver=r, ct_source=CT)
    assert p2["breakdown"]["resolver_errors"], "P2 の記録に理由が無い"
    p3 = run_p3(run_id=RUN, resolver=r)
    assert p3["breakdown"]["resolver_errors"], "P3 の記録に理由が無い"


def test_時間切れのときは待たずに次のリゾルバに移る(monkeypatch):
    """**待つのは全リゾルバが一巡してだめだったときだけ。**

    2026-10-31 の米国計測で、P4 の投げ直しが 34% あり、1台目に 1・3・9 秒
    待ってから2台目に移っていたため持ち時間で止まった。
    """
    import dns.exception
    import dns.message

    from mailauth import resolver as resolver_mod

    ok = dns.message.make_response(dns.message.make_query("a.example", "MX"))
    asked: list[str] = []

    def udp(query, nameserver, **kw):
        asked.append(nameserver)
        if nameserver == "203.0.113.1":
            raise dns.exception.Timeout
        return ok

    slept: list[float] = []
    monkeypatch.setattr(resolver_mod.dns.query, "udp", udp)
    monkeypatch.setattr(resolver_mod.time, "sleep", slept.append)
    r = resolver_mod.DnsResolver(
        nameservers=["203.0.113.1", "203.0.113.2"], qps=0, retries=3, backoff=(1, 3, 9)
    )
    answer = r.query("a.example", "MX")
    assert answer.observed is True
    assert asked == ["203.0.113.1", "203.0.113.2"]
    assert slept == [], "1台目の時間切れで待っている"
    assert (r.stats["failovers"], r.stats["retries"]) == (1, 0)


def test_全リゾルバがだめなら待ってもう一巡し_投げる総数は変わらない(monkeypatch):
    import dns.exception

    from mailauth import resolver as resolver_mod

    asked: list[str] = []

    def udp(query, nameserver, **kw):
        asked.append(nameserver)
        raise dns.exception.Timeout

    slept: list[float] = []
    monkeypatch.setattr(resolver_mod.dns.query, "udp", udp)
    monkeypatch.setattr(resolver_mod.time, "sleep", slept.append)
    r = resolver_mod.DnsResolver(nameservers=["a", "b", "c"], qps=0, retries=3, backoff=(1, 3, 9))
    answer = r.query("x.example", "MX")
    assert answer.observed is False and answer.rcode == "TIMEOUT"
    # 以前と同じ (retries+1) × リゾルバ数 = 12 本。待つのは巡の間の3回だけ
    assert asked == ["a", "b", "c"] * 4
    assert slept == [1, 3, 9]
    assert r.stats["retries"] == 3
    assert r.stats["failures"] == 1


class _LoopbackDns:
    """127.0.0.1 で答える DNS。**外には出ない。** 送信元ポートを覚える。

    `late` に入れた名前には、問い合わせ側が時間切れにしたあとで答える
    （使い回すソケットに、前の問い合わせへの応答が遅れて届く状況）。
    """

    def __init__(self, late: set[str] | None = None, delay: float = 0.3):
        import socket
        import threading

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.late = late or set()
        self.delay = delay
        self.source_ports: list[int] = []
        self._timers: list = []
        self._stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        import threading

        import dns.message

        self.sock.settimeout(0.1)
        while not self._stop:
            try:
                wire, addr = self.sock.recvfrom(4096)
            except OSError:
                continue
            self.source_ports.append(addr[1])
            q = dns.message.from_wire(wire)
            resp = dns.message.make_response(q).to_wire()
            name = q.question[0].name.to_text().rstrip(".")
            if name in self.late:
                timer = threading.Timer(self.delay, self._send_late, (resp, addr))
                self._timers.append(timer)
                timer.start()
            else:
                self.sock.sendto(resp, addr)

    def _send_late(self, resp, addr):
        try:
            self.sock.sendto(resp, addr)
        except OSError:
            pass

    def close(self):
        self._stop = True
        for timer in self._timers:
            timer.join(timeout=2)
        self._thread.join(timeout=2)
        self.sock.close()


def _loopback_resolver(server, monkeypatch, **kw):
    from mailauth import resolver as resolver_mod

    real_udp = resolver_mod.dns.query.udp

    def udp(q, where, **k):
        return real_udp(q, where, port=server.port, **k)

    monkeypatch.setattr(resolver_mod.dns.query, "udp", udp)
    monkeypatch.setattr(resolver_mod.time, "sleep", lambda s: None)
    return resolver_mod.DnsResolver(nameservers=["127.0.0.1"], qps=0, cache=False, **kw)


def test_UDP_のソケットは使い回し_決まった本数ごとに開き直す(monkeypatch):
    """**1本ごとに送信元ポートを変えない。** 2026-10-31 の米国計測で問い合わせの
    34〜47% が時間切れになった。外側の NAT の対応表があふれた、という見立て。
    """
    from mailauth import resolver as resolver_mod

    server = _LoopbackDns()
    try:
        r = _loopback_resolver(server, monkeypatch, retries=0)
        n = resolver_mod.UDP_SOCKET_REUSE + 5
        for i in range(n):
            assert r.query(f"n{i}.example", "MX").observed
        r.close()
    finally:
        server.close()
    assert len(server.source_ports) == n
    assert len(set(server.source_ports)) == 2, "使い回していない、または開き直していない"


def test_遅れて届いた前の応答を今の答えと取り違えない(monkeypatch):
    server = _LoopbackDns(late={"slow.example"}, delay=0.3)
    try:
        r = _loopback_resolver(server, monkeypatch, retries=0, timeout=0.1)
        first = r.query("slow.example", "MX")
        import time as _t

        _t.sleep(0.4)  # 遅れた応答がソケットに届くのを待つ
        second = r.query("fast.example", "MX")
        r.close()
    finally:
        server.close()
    assert first.rcode == "TIMEOUT"
    assert second.observed is True
    assert second.name == "fast.example"
    assert r.stats["timeouts@127.0.0.1"] == 1


# ===========================================================================
# 主ドメインの下のよく使われる名前（BACKLOG 33）
# ===========================================================================


def test_p2_adds_common_labels_under_the_primary_domain(seeded_run):
    """`mail.` / `email.` を主ドメインの下に足す。**apex の発見経路には混ぜない。**"""
    _run_subdomain_p2()
    df = candidates()
    rows = df[df["domain"] == "email.sample-info.co.jp"]
    assert len(rows) == 1, sorted(df["domain"])
    assert rows.iloc[0]["discovery_method"] == "common_label"
    assert not bool(rows.iloc[0]["is_apex"])
    apex = set(df[df["domain"] == "sample-info.co.jp"]["discovery_method"])
    assert "common_label" not in apex


def test_p2_common_labels_do_not_replace_found_subdomains(seeded_run):
    """rua で見つけた `mail.` は rua のまま。推測の名前で上書きしない。"""
    _run_subdomain_p2()
    df = candidates()
    methods = set(df[df["domain"] == "mail.sample-info.co.jp"]["discovery_method"])
    assert "dmarc_rua" in methods
    assert "common_label" not in methods


def test_p3_drops_common_labels_whose_mx_is_a_wildcard(seeded_run):
    """**どんな名前にも MX が返る apex** の `email.` を、自分の MX と数えない。"""
    from mailauth.p3_domains.runner import WILDCARD_PROBE_LABEL

    answers = {
        **SUBDOMAIN_ANSWERS,
        ("email.sample-info.co.jp", "MX"): make_answer(
            "email.sample-info.co.jp", "MX", ["mx.sample-info.co.jp."]
        ),
        (f"{WILDCARD_PROBE_LABEL}.sample-info.co.jp", "MX"): make_answer(
            f"{WILDCARD_PROBE_LABEL}.sample-info.co.jp", "MX", ["mx.sample-info.co.jp."]
        ),
    }
    run_p2(run_id=RUN, resolver=StaticResolver(answers), ct_source=CT)
    out = run_p3(run_id=RUN, resolver=StaticResolver(answers))
    df = domains()
    row = df[df["domain"] == "email.sample-info.co.jp"].iloc[0]
    assert not bool(row["is_measured"])
    assert row["exclusion_reason"] == "subdomain_without_own_mail"
    assert out["breakdown"]["common_label_wildcard_mx"] >= 1


def test_p3_keeps_a_common_label_with_its_own_mx(seeded_run):
    """ワイルドカードでなければ、自分の MX を持つ `email.` は測る。"""
    answers = {
        **SUBDOMAIN_ANSWERS,
        ("email.sample-info.co.jp", "MX"): make_answer(
            "email.sample-info.co.jp", "MX", ["mx.sample-info.co.jp."]
        ),
    }
    run_p2(run_id=RUN, resolver=StaticResolver(answers), ct_source=CT)
    out = run_p3(run_id=RUN, resolver=StaticResolver(answers))
    df = domains()
    row = df[df["domain"] == "email.sample-info.co.jp"].iloc[0]
    assert bool(row["is_measured"])
    assert out["breakdown"]["common_label_wildcard_mx"] == 0


def test_p2_公式サイトのリンク先で確かめられたドメインを候補にする(seeded_run):
    """BACKLOG 44。リンク先の判定は site_links.py の検査で見ている。ここは繋ぎ込み。"""
    from mailauth.site_links import SiteLinkSource

    seeds = sorted(SEED_DOMAINS.values())
    own = seeds[0]
    entity = next(k for k, v in SEED_DOMAINS.items() if v == own)
    entities = pd.read_parquet(seeded_run)
    name = str(entities.set_index("entity_id").loc[entity, "name"])
    pages = {
        f"https://www.{own}/": f'<title>{name}</title><a href="https://www.brand-site.jp/">b</a>',
        "https://www.brand-site.jp/": f"<title>{name} ブランドサイト</title>",
    }
    source = SiteLinkSource(pages.get, lambda d: d == "brand-site.jp", concurrency=1)
    result = _run_p2(site_source=source)
    df = candidates()
    hit = df[(df["domain"] == "brand-site.jp") & (df["entity_id"] == entity)]
    assert set(hit["discovery_method"]) == {"site_link"}
    assert result["breakdown"]["site_link"]["found"] == 1


def test_p2_有報の公告ドメインを候補にする(seeded_run, tmp_path, monkeypatch):
    """BACKLOG 46。koukoku-scan の一覧（EDINET コード → ドメイン）を P2 が使う。"""
    from mailauth.p1_population import edinet_koukoku as ek

    entities = pd.read_parquet(seeded_run)
    row = entities[entities["entity_id"] == "jp:1234567890123"].iloc[0]
    code = str(row["edinet_code"])
    csv_path = tmp_path / "koukoku.csv"
    ek.write_scan(csv_path, {code: ("S1", ["sample-info-hd.com"], "2026-11-06")})
    monkeypatch.setattr(ek, "SCAN_CSV", str(csv_path))
    _run_p2()
    df = candidates()
    hit = df[(df["domain"] == "sample-info-hd.com") & (df["entity_id"] == "jp:1234567890123")]
    assert set(hit["discovery_method"]) == {"edinet_koukoku"}


def test_p2_リンク先の経路が落ちても_P2_は止まらない(seeded_run):
    class Broken:
        def discover(self, companies):
            raise RuntimeError("boom")

    result = _run_p2(site_source=Broken())
    assert result["breakdown"]["site_link"]["error"].startswith("RuntimeError")
    assert "SITE_LINK_FAILED" in {w["code"] for w in result["warnings"]}


def test_p2_前の公式サイトも候補にする(seeded_run):
    """BACKLOG 48。P1 で公式サイトを置き換えたときの前の公式サイト（alt_domains）。"""
    df = pd.read_parquet(seeded_run)
    df["alt_domains"] = [
        ["old-brand.com"] if e == "jp:1234567890123" else [] for e in df["entity_id"]
    ]
    pq.write_table(
        pa.Table.from_pandas(df, schema=ENTITY_ARROW_SCHEMA, preserve_index=False),
        seeded_run, compression="zstd",
    )
    _run_p2()
    c = candidates()
    hit = c[(c["domain"] == "old-brand.com") & (c["entity_id"] == "jp:1234567890123")]
    assert set(hit["discovery_method"]) == {"official_alt"}


def test_p2_は起点のある会社にも組織名検索のキャッシュを使う(seeded_run):
    """公式サイトの配下を引くドメイン検索では、別の登録ドメインは出てこない。
    起点のある会社にも、補充が埋めた組織名検索のキャッシュだけを使う（2026-11-07）。
    """
    import pandas as pd

    entities = pd.read_parquet(phase_output(RUN, "p1_population", "entities.parquet"))
    seeded = [r for _, r in entities.iterrows() if str(r["entity_id"]) in SEED_DOMAINS]
    target = seeded[0]
    name = str(target["name_en"] or target["name"])

    class Cached(StaticCtSource):
        def cached_org(self, n):
            if n == name:
                return CtResult(domain=f"org={n}", found=["group-brand.co.jp"], from_cache=True)
            return None

    ct = Cached(dict(CT.mapping))
    out = run_p2(run_id=RUN, resolver=StaticResolver(ANSWERS), ct_source=ct)
    df = candidates()
    rows = df[(df["entity_id"] == str(target["entity_id"]))
              & (df["discovery_method"] == "ct_org")]
    assert list(rows["domain"]) == ["group-brand.co.jp"]
    # 起点のある会社は**取りにいっていない**（キャッシュだけ）
    assert name not in ct.org_calls
    assert out["breakdown"]["ct_org"]["seeded_cached"] == 1


def test_p2_グループ会社の母集団はCTとリンク先を読まない(seeded_run):
    """candidates.yaml の per_population（BACKLOG 52）。起点が数千ある
    グループ会社で crt.sh を引くと、P2 が終わらず補充の枠も食う。"""
    df = pd.read_parquet(seeded_run)
    df["population_ids"] = [["jp-all-listed-group"] for _ in range(len(df))]
    pq.write_table(
        pa.Table.from_pandas(df, schema=ENTITY_ARROW_SCHEMA, preserve_index=False),
        seeded_run,
        compression="zstd",
    )
    # CT は月のキャッシュだけを読む（crt.sh は引かない。補充が CertSpotter で埋める）
    import json

    from mailauth.ctlog import pending_path
    from mailauth.paths import cache_root

    cached = cache_root() / "crtsh" / f"month={RUN}" / "sample-info.co.jp.json"
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps({"found": ["sample-info.co.jp", "sample-info-mail.jp"],
                                  "month": RUN, "source": "certspotter"}))
    result = run_p2(run_id=RUN, resolver=StaticResolver(ANSWERS))
    methods = result["breakdown"]["by_discovery_method"]
    assert methods["official_url"] == 3
    assert methods.get("ct_log") == 2  # キャッシュにあった1社ぶんだけ
    assert "ct.cache_only" in result["breakdown"]["per_population_override"]
    assert result["breakdown"]["ct"]["not_cached"] == 2
    assert result["status"] == "success"
    pend = json.loads(pending_path(cache_root() / "crtsh", RUN,
                                   "jp-all-listed-group").read_text())
    assert pend["via"] == "certspotter" and len(pend["pending"]) == 2
    # メールの痕跡は引く
    assert methods["spf_redirect"] == 1


def test_p2_CTのメール用らしい名前をサブドメインの候補にする(seeded_run):
    from mailauth.ctlog import StaticCtSource

    ct = StaticCtSource(
        {"sample-info.co.jp": ["sample-info.co.jp"]},
        mail_names={"sample-info.co.jp": ["news.sample-info.co.jp", "mail.unrelated.jp"]},
    )
    result = run_p2(run_id=RUN, resolver=StaticResolver(ANSWERS), ct_source=ct)
    df = candidates()
    subs = df[df["domain"] == "news.sample-info.co.jp"]
    assert list(subs["discovery_method"]) == ["ct_mail_name"]
    assert not subs.iloc[0]["is_apex"]
    # 所有の裏付けの無い apex の配下は足さない
    assert not (df["domain"] == "mail.unrelated.jp").any()
    assert result["breakdown"]["ct_mail_name_candidates"] >= 1


def test_p2_組織名の積み残しは日経225の会社を前に置く(seeded_run, tmp_path, monkeypatch):
    """補充は crt.sh が遅く、15 分で 40 件ほどしか引けない（2026-11-07）。
    派生の母集団（日経225）の会社を先に引けるよう、積み残しの前に置く。"""
    import json

    from mailauth.p1_population import index_members

    entities = pd.read_parquet(phase_output(RUN, "p1_population", "entities.parquet"))
    seeded = [r for _, r in entities.iterrows() if str(r["entity_id"]) in SEED_DOMAINS]
    assert len(seeded) >= 2
    names = [str(r["name_en"] or r["name"]) for r in seeded]
    last = seeded[-1]
    code_list = tmp_path / "n225.csv"
    code_list.write_text(f"securities_code\n{last['securities_code']}\n", encoding="utf-8")
    monkeypatch.setattr(index_members, "load_derived", lambda *a, **k: [
        index_members.DerivedPopulation(id="jp-nikkei225", label="x", parent="jp-all-listed",
                                        member_list=str(code_list)),
    ])

    class Cached(StaticCtSource):
        cache_dir = tmp_path / "crtsh"

        def cached_org(self, n):
            return None

    out = run_p2(run_id=RUN, resolver=StaticResolver(ANSWERS), ct_source=Cached(dict(CT.mapping)))
    path = out["breakdown"]["ct_org"]["org_pending_path"]
    pending = json.loads(open(path, encoding="utf-8").read())["pending"]
    want_first = str(last["name_en"] or last["name"])
    assert pending[0] == want_first
    assert set(pending) >= set(names)
    assert out["breakdown"]["ct_org"]["seeded_pending_first"] == 1
