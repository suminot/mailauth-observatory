"""P7 集計。

検証の主眼は DESIGN.md P7 の受け入れ基準3つ。
  1. 秘匿後の合計値から個社が逆算できないこと（2次秘匿）
  2. 企業数ベースとドメインベースの両方が出力されていること
  3. 前月差分が「消えた」と「取れなかった」を混同していないこと
"""

from __future__ import annotations

import datetime as dt
import json

import pytest

from mailauth.contracts import (
    ENTITY_ARROW_SCHEMA,
    FACT_ARROW_SCHEMA,
    INFERENCE_ARROW_SCHEMA,
    MIN_CELL_SIZE,
    SUPPRESSED_SECTOR_CODE,
    DkimStatus,
    EntityStatus,
    ParkClass,
    PolicyLabel,
)
from mailauth.io import read_parquet, write_parquet
from mailauth.p7_aggregate import MissingInputError, suppress
from mailauth.p7_aggregate import delta as delta_mod
from mailauth.p7_aggregate import run as run_p7
from mailauth.p7_aggregate.metrics import DomainRow, aggregate
from mailauth.paths import gold_dir, phase_output

RUN = "2026-08"
PREV = "2026-07"
MONTH = dt.date(2026, 8, 1)
POP = "jp-all-listed"


# ===========================================================================
# セル秘匿
# ===========================================================================


def test_cells_below_the_threshold_are_suppressed():
    plan = suppress.plan({"1": 40, "2": 30, "3": 2, "4": 1})
    assert plan.suppressed == ["3", "4"]
    assert plan.published == ["1", "2"]
    assert not plan.secondary


def test_a_single_suppressed_cell_pulls_in_a_second_one():
    """秘匿セルが1つだと合計から引き算で復元できる（2次秘匿）。"""
    plan = suppress.plan({"1": 100, "2": 40, "3": 2})
    assert plan.secondary == ["2"]
    assert plan.suppressed == ["2", "3"]
    assert plan.published == ["1"]
    assert "2次秘匿" in " / ".join(plan.notes)


def test_nothing_is_suppressed_when_all_cells_are_large():
    plan = suppress.plan({"1": 100, "2": 40, "3": 30})
    assert plan.suppressed == []
    assert plan.published == ["1", "2", "3"]


def test_recoverability_check():
    counts = {"1": 100, "2": 40, "3": 2}
    # 1つだけ秘匿 → 合計から引ける
    assert suppress.is_recoverable(counts, ["3"]) is True
    # 2つ以上でも合計が閾値未満なら候補が狭すぎる
    assert suppress.is_recoverable({"a": 1, "b": 2, "c": 50}, ["a", "b"]) is True
    assert suppress.is_recoverable(counts, ["2", "3"]) is False
    assert suppress.is_recoverable(counts, []) is False


def test_threshold_is_five():
    """k=5 が k-匿名性の実務値（DESIGN.md P7）。"""
    assert MIN_CELL_SIZE == 5
    assert suppress.plan({"a": 5, "b": 5, "c": 5}).suppressed == []
    assert suppress.plan({"a": 4, "b": 4, "c": 50}).suppressed == ["a", "b"]


# ===========================================================================
# 指標
# ===========================================================================


def _row(**kwargs) -> DomainRow:
    base = {
        "domain_id": "d:1",
        "entity_id": "jp:1",
        "is_apex": True,
        "observed": True,
        "spf_present": False,
        "dmarc_present": False,
        "effective_7489": None,
        "applied_7489": None,
        "sp_effective_7489": None,
        "sp_weaker": False,
        "dmarc_p": None,
        "policy_label": None,
        "dkim_status": None,
        "mta_sts_present": False,
        "tls_rpt_present": False,
        "bimi_present": False,
        "bimi_has_vmc": False,
        "dnssec_signed": False,
        "dane_present": False,
        "dane_orphan": False,
    }
    base.update(kwargs)
    return DomainRow(**base)


def _agg(rows, total_entities=3):
    return aggregate(rows, measured_month=MONTH, population_id=POP, total_entities=total_entities)


def test_unobserved_domains_are_excluded_from_the_denominator():
    """取れなかったドメインを分母に入れると「未対応」に化ける（原則5）。"""
    stats = _agg(
        [
            _row(domain_id="d:1", spf_present=True),
            _row(domain_id="d:2", observed=False),
        ]
    )
    assert stats.total_domains == 2
    assert stats.observed_domains == 1
    assert stats.spf_adopted_domains == 1
    # 1/1 = 100%。1/2 = 50% としてはいけない


def test_both_entity_and_domain_bases_are_reported():
    """ドメイン数だけで語ると多ドメイン企業の重みが不当に増す。"""
    stats = _agg(
        [
            _row(domain_id="d:1", entity_id="jp:1", dmarc_present=True),
            _row(domain_id="d:2", entity_id="jp:1", dmarc_present=True),
            _row(domain_id="d:3", entity_id="jp:2", dmarc_present=True),
        ]
    )
    assert stats.dmarc_adopted_domains == 3
    assert stats.dmarc_adopted_entities == 2


def test_entity_denominator_includes_companies_without_domains():
    """ドメインを持つ企業だけを数えると採用率が実態より高く出る。"""
    stats = _agg([_row(entity_id="jp:1", spf_present=True)], total_entities=10)
    assert stats.total_entities == 10
    assert stats.spf_adopted_entities == 1


def test_nominal_and_enforced_reject_are_separated():
    """`p=reject` と書いてあることと、効いていることは別の事実。"""
    stats = _agg(
        [
            _row(
                domain_id="d:1",
                dmarc_p="reject",
                effective_7489="reject",
                policy_label=PolicyLabel.ENFORCED_REJECT,
            ),
            # pct=10 で名目のみ
            _row(
                domain_id="d:2",
                dmarc_p="reject",
                effective_7489="quarantine",
                policy_label=PolicyLabel.NOMINAL_REJECT_WEAK_PCT,
            ),
            # rua が無く可視性ゼロ
            _row(
                domain_id="d:3",
                dmarc_p="reject",
                effective_7489="reject",
                policy_label=PolicyLabel.BLIND_REJECT,
            ),
        ]
    )
    assert stats.nominal_reject_domains == 3
    assert stats.enforced_reject_domains == 1
    assert stats.blind_reject_domains == 1


def test_subdomain_policy_is_counted_apart_from_the_domain_itself():
    """`p=reject; sp=none` を「reject 達成」だけで数えない。

    **apex だけ見ると達成側に入る**が、その会社の実際のメールドメインが
    サブドメインなら、そちらは無防備である（BACKLOG 14）。
    """
    stats = _agg(
        [
            # 自分も配下も reject（sp= 無しの継承）
            _row(
                domain_id="d:1",
                dmarc_p="reject",
                effective_7489="reject",
                sp_effective_7489="reject",
                sp_weaker=False,
                policy_label=PolicyLabel.ENFORCED_REJECT,
            ),
            # 自分は reject、配下は none
            _row(
                domain_id="d:2",
                dmarc_p="reject",
                effective_7489="reject",
                sp_effective_7489="none",
                sp_weaker=True,
                policy_label=PolicyLabel.ENFORCED_REJECT,
            ),
            # どちらも none
            _row(
                domain_id="d:3",
                dmarc_p="none",
                effective_7489="none",
                sp_effective_7489="none",
                sp_weaker=False,
            ),
        ]
    )
    # 既存の指標は apex 自身の p= のまま。**定義を黙って変えない**
    assert stats.dmarc_enforced_domains == 2
    # 配下に効いているのは1件だけ
    assert stats.sp_enforced_domains == 1
    assert stats.sp_weaker_domains == 1


def test_unobserved_domains_do_not_reach_the_subdomain_metrics():
    """観測できなかったものを分母にも分子にも入れない（原則5）。"""
    stats = _agg(
        [
            _row(
                domain_id="d:1",
                observed=False,
                effective_7489="reject",
                sp_effective_7489="reject",
                sp_weaker=True,
            )
        ]
    )
    assert stats.sp_enforced_domains == 0
    assert stats.sp_weaker_domains == 0


def test_enforced_quarantine_is_not_counted_as_enforced_reject():
    """quarantine を reject の欄に混ぜない（ラベルの流用を戻した回帰）。"""
    stats = _agg(
        [
            _row(
                dmarc_p="quarantine",
                effective_7489="quarantine",
                policy_label=PolicyLabel.ENFORCED_QUARANTINE,
            )
        ]
    )
    assert stats.enforced_reject_domains == 0
    assert stats.nominal_reject_domains == 0
    # 強制していること自体は dmarc_enforced_* に出る
    assert stats.dmarc_enforced_domains == 1


def test_dkim_not_found_is_not_the_same_as_unset():
    stats = _agg(
        [
            _row(domain_id="d:1", dkim_status=DkimStatus.DETECTED),
            _row(domain_id="d:2", dkim_status=DkimStatus.NOT_FOUND_IN_KNOWN_SELECTORS),
            # 階層C はセレクタを投げていないので、どちらにも数えない
            _row(domain_id="d:3", dkim_status=DkimStatus.NOT_APPLICABLE),
        ]
    )
    assert stats.dkim_detected_domains == 1
    assert stats.dkim_not_found_domains == 1


def test_dane_orphan_is_excluded_from_valid():
    """TLSA があっても親ゾーンが未署名なら DANE は実効しない。"""
    stats = _agg(
        [
            _row(domain_id="d:1", dane_present=True, dnssec_signed=True),
            _row(domain_id="d:2", dane_present=True, dane_orphan=True),
        ]
    )
    assert stats.dane_domains == 2
    assert stats.dane_dnssec_valid == 1
    assert stats.dane_orphan == 1


def test_maturity_stage_distribution_covers_all_five_stages():
    stats = _agg(
        [
            _row(domain_id="d:1"),
            _row(
                domain_id="d:2",
                spf_present=True,
                dmarc_present=True,
                dkim_status=DkimStatus.DETECTED,
                effective_7489="reject",
            ),
        ]
    )
    dist = json.loads(stats.maturity_stage_dist)
    assert sorted(dist) == ["0", "1", "2", "3", "4"]
    assert dist["0"] == 1
    assert dist["2"] == 1


def test_park_metrics_split_sending_from_parked():
    rows = [
        _row(domain_id="d:1", park_class=ParkClass.ACTIVE_SENDING, effective_7489="reject"),
        _row(domain_id="d:2", park_class=ParkClass.HARDENED_PARKED),
        _row(domain_id="d:3", park_class=ParkClass.NEGLECTED),
        # 矛盾はパーク分母に入れない
        _row(domain_id="d:4", park_class=ParkClass.INCONSISTENT),
    ]
    stats = _agg(rows)
    assert stats.sending_domains == 1
    assert stats.sending_enforced == 1
    assert stats.parked_domains == 2
    assert stats.parked_hardened == 1
    assert stats.parked_neglected == 1
    assert stats.park_defense_rate == 0.5


def test_park_defense_rate_is_none_when_there_are_no_parked_domains():
    """0 と「分母が無い」を混ぜない。"""
    stats = _agg([_row(park_class=ParkClass.ACTIVE_SENDING)])
    assert stats.park_defense_rate is None


# ===========================================================================
# 前月差分
# ===========================================================================


def _fact(domain_id: str, **kwargs) -> dict:
    base = {
        "domain_id": domain_id,
        "entity_id": "jp:1",
        "observed": True,
        "record_present": True,
        "effective_7489": "none",
    }
    base.update(kwargs)
    return base


def test_unobserved_is_not_treated_as_disappeared():
    """SERVFAIL のドメインは消えていない（受け入れ基準）。"""
    result = delta_mod.compute(
        [_fact("d:1", observed=False, record_present=None)],
        [_fact("d:1")],
        before_previous=[_fact("d:1")],
    )
    assert result.domains_disappeared == 0
    assert result.domains_unobserved_this_month == 1


def test_policy_changes_are_not_judged_without_an_observation():
    result = delta_mod.compute(
        [_fact("d:1", observed=False, effective_7489=None)],
        [_fact("d:1", effective_7489="reject")],
    )
    assert result.policy_downgraded == 0


def test_policy_upgrade_and_downgrade():
    result = delta_mod.compute(
        [
            _fact("d:1", effective_7489="reject"),
            _fact("d:2", effective_7489="none"),
        ],
        [
            _fact("d:1", effective_7489="none"),
            _fact("d:2", effective_7489="quarantine"),
        ],
    )
    assert result.policy_upgraded == 1
    assert result.policy_downgraded == 1


def test_disappearance_needs_two_consecutive_absences():
    """1回の不在は一時的な DNS 障害と区別できない。"""
    absent = _fact("d:1", record_present=False)
    present = _fact("d:1")

    once = delta_mod.compute([absent], [present], before_previous=[present])
    assert once.domains_disappeared == 0

    twice = delta_mod.compute([absent], [absent], before_previous=[present])
    assert twice.domains_disappeared == 1


def test_delta_is_skipped_without_a_previous_month():
    result = delta_mod.compute([_fact("d:1")], None)
    assert result.skipped is True
    assert result.policy_upgraded == 0


def test_entity_churn():
    result = delta_mod.compute(
        [_fact("d:1")],
        [_fact("d:1")],
        current_entities={"a", "b"},
        previous_entities={"a", "c"},
    )
    assert result.entities_new == 1
    assert result.entities_removed == 1


# ===========================================================================
# P7 の通し
# ===========================================================================


def _write_entities(n_per_sector: dict[str, int], run_id: str = RUN) -> list[str]:
    rows = []
    ids: list[str] = []
    for code, count in sorted(n_per_sector.items()):
        for i in range(count):
            entity_id = f"jp:{code}-{i}"
            ids.append(entity_id)
            rows.append(
                {
                    "entity_id": entity_id,
                    "run_id": run_id,
                    "country": "JP",
                    "population_ids": [POP],
                    "name": f"{code}社{i}",
                    "name_normalized": f"{code}{i}",
                    "common12_code": code,
                    "common12_label": f"業種{code}",
                    "status": EntityStatus.ACTIVE,
                }
            )
    write_parquet(
        rows,
        phase_output(run_id, "p1_population", "entities.parquet"),
        ENTITY_ARROW_SCHEMA,
    )
    return ids


def _write_facts(entity_ids: list[str], run_id: str = RUN, **overrides) -> None:
    rows = []
    for i, entity_id in enumerate(entity_ids):
        row = {
            "fact_id": f"f:{i}",
            "domain_id": f"d:{entity_id}",
            "entity_id": entity_id,
            "run_id": run_id,
            "measured_month": dt.date(int(run_id[:4]), int(run_id[5:7]), 1),
            "observed": True,
            "record_present": True,
            "spf_present": True,
            "dmarc_present": True,
            "dmarc_p": "reject",
            "effective_7489": "reject",
            "policy_label": PolicyLabel.ENFORCED_REJECT,
        }
        row.update(overrides)
        rows.append(row)
    write_parquet(rows, phase_output(run_id, "p5_parse", "facts.parquet"), FACT_ARROW_SCHEMA)


def _write_inferences(entity_ids: list[str], park_class: str) -> None:
    rows = [
        {
            "inference_id": f"i:{i}",
            "domain_id": f"d:{entity_id}",
            "entity_id": entity_id,
            "run_id": RUN,
            "measured_month": MONTH,
            "category": "mail_platform",
            "vendor": "Microsoft",
            "confidence": "high",
            "park_class": park_class,
        }
        for i, entity_id in enumerate(entity_ids)
    ]
    write_parquet(
        rows,
        phase_output(RUN, "p6_infer", "inferences.parquet"),
        INFERENCE_ARROW_SCHEMA,
    )


def _gold(name: str):
    frame = read_parquet(gold_dir("2026-08") / name)
    assert frame is not None
    return frame


def test_p7_requires_facts():
    with pytest.raises(MissingInputError, match="p5-parse"):
        run_p7(run_id=RUN)


def test_p7_requires_entities():
    _write_facts(["jp:1"])
    with pytest.raises(MissingInputError, match="p1-population"):
        run_p7(run_id=RUN)


def test_p7_writes_gold():
    ids = _write_entities({"1": 8, "2": 6})
    _write_facts(ids)
    _write_inferences(ids, ParkClass.ACTIVE_SENDING)

    result = run_p7(run_id=RUN)
    assert result["status"] == "success"

    overall = _gold("stats_overall.parquet")
    assert len(overall) == 1
    row = overall.iloc[0]
    assert row["population_id"] == POP
    assert row["total_entities"] == 14
    assert row["total_domains"] == 14
    assert row["observed_domains"] == 14
    assert row["enforced_reject_domains"] == 14
    assert row["sending_domains"] == 14

    sectors = _gold("stats_by_sector.parquet")
    assert set(sectors["common12_code"]) == {"1", "2"}
    assert not sectors["suppressed"].any()


def test_p7_suppresses_small_sectors_and_avoids_recovery():
    """秘匿セルが1つになるなら2つ目を巻き込む（受け入れ基準）。"""
    ids = _write_entities({"1": 30, "2": 8, "3": 2})
    _write_facts(ids)

    result = run_p7(run_id=RUN)
    sectors = _gold("stats_by_sector.parquet")
    by_code = dict(zip(sectors["common12_code"], sectors["suppressed"], strict=True))

    # 3 だけでは合計から逆算できるので 2 も巻き込む
    assert set(by_code) == {"1", SUPPRESSED_SECTOR_CODE}
    assert bool(by_code[SUPPRESSED_SECTOR_CODE]) is True
    merged = sectors[sectors["common12_code"] == SUPPRESSED_SECTOR_CODE].iloc[0]
    assert merged["n_entities"] == 10
    assert result["breakdown"]["suppressed_sectors"] == 1
    assert any(w["code"] == "CELL_SUPPRESSED" for w in result["warnings"])
    # 逆算可能な状態のまま出していない
    assert not any(w["code"] == "SUPPRESSION_RECOVERABLE" for w in result["warnings"])


def test_p7_excludes_delisted_entities():
    """「消えた会社」を現況の分母に入れない。"""
    ids = _write_entities({"1": 6})
    frame = read_parquet(phase_output(RUN, "p1_population", "entities.parquet"))
    frame.loc[0, "status"] = EntityStatus.DELISTED
    write_parquet(
        frame, phase_output(RUN, "p1_population", "entities.parquet"), ENTITY_ARROW_SCHEMA
    )
    _write_facts(ids)

    run_p7(run_id=RUN)
    assert _gold("stats_overall.parquet").iloc[0]["total_entities"] == 5


def test_p7_warns_when_a_domain_has_no_entity():
    _write_entities({"1": 6})
    _write_facts(["jp:ghost"])
    result = run_p7(run_id=RUN)
    assert any(w["code"] == "DOMAIN_WITHOUT_ENTITY" for w in result["warnings"])
    assert _gold("stats_overall.parquet").iloc[0]["total_domains"] == 0


def test_p7_records_the_previous_month_delta():
    ids = _write_entities({"1": 6})
    _write_entities({"1": 6}, run_id=PREV)
    _write_facts(
        ids, run_id=PREV, effective_7489="none", dmarc_p="none", policy_label=PolicyLabel.MONITORING
    )
    _write_facts(ids)

    result = run_p7(run_id=RUN)
    d = json.loads(_gold("stats_overall.parquet").iloc[0]["delta_prev_month"])
    assert d["policy_upgraded"] == 6
    assert d["skipped"] is False
    assert result["breakdown"]["delta_prev_month"][POP]["policy_upgraded"] == 6


def test_p7_does_not_report_unobserved_domains_as_gone():
    ids = _write_entities({"1": 6})
    _write_entities({"1": 6}, run_id=PREV)
    _write_facts(ids, run_id=PREV)
    _write_facts(
        ids,
        observed=False,
        record_present=None,
        spf_present=None,
        dmarc_present=None,
        effective_7489=None,
        dmarc_p=None,
        policy_label=None,
    )

    result = run_p7(run_id=RUN)
    d = json.loads(_gold("stats_overall.parquet").iloc[0]["delta_prev_month"])
    assert d["domains_disappeared"] == 0
    assert d["domains_unobserved_this_month"] == 6
    assert any(w["code"] == "DOMAINS_UNOBSERVED" for w in result["warnings"])
    # 分母から外れるので採用率が 0% になるのではなく、分母自体が 0 になる
    assert _gold("stats_overall.parquet").iloc[0]["observed_domains"] == 0


def test_p7_warns_without_inferences():
    ids = _write_entities({"1": 6})
    _write_facts(ids)
    result = run_p7(run_id=RUN)
    assert any(w["code"] == "NO_INFERENCES" for w in result["warnings"])
    assert _gold("stats_overall.parquet").iloc[0]["parked_domains"] == 0


def test_p7_does_not_leak_market_segment_into_gold():
    """market_segment は内部の集計軸専用。公開成果物には出さない。"""
    ids = _write_entities({"1": 6})
    _write_facts(ids)
    run_p7(run_id=RUN)
    for name in ("stats_overall.parquet", "stats_by_sector.parquet"):
        assert "market_segment" not in _gold(name).columns


def test_p7_is_idempotent():
    ids = _write_entities({"1": 6})
    _write_facts(ids)
    run_p7(run_id=RUN)
    path = gold_dir("2026-08") / "stats_overall.parquet"
    first = path.read_bytes()
    run_p7(run_id=RUN)
    assert path.read_bytes() == first


def test_p7_skips_entities_without_common12():
    ids = _write_entities({"1": 6})
    frame = read_parquet(phase_output(RUN, "p1_population", "entities.parquet"))
    frame.loc[0, "common12_code"] = None
    write_parquet(
        frame, phase_output(RUN, "p1_population", "entities.parquet"), ENTITY_ARROW_SCHEMA
    )
    _write_facts(ids)

    result = run_p7(run_id=RUN)
    assert any(w["code"] == "COMMON12_UNMAPPED" for w in result["warnings"])
    # 全社統計の分母は減らない。業種別からだけ外れる
    assert _gold("stats_overall.parquet").iloc[0]["total_entities"] == 6


# --------------------------------------------------------------------------
# 同じ月に複数の母集団を置く
# --------------------------------------------------------------------------


def _gold_row(population_id: str, month: str = "2026-09", observed: int = 100) -> dict:
    """スキーマの必須列を埋めた最小の stats_overall 行。"""
    import datetime as dt

    from mailauth.contracts import STATS_OVERALL_ARROW_SCHEMA

    row: dict = {}
    for field in STATS_OVERALL_ARROW_SCHEMA:
        row[field.name] = None
    row["population_id"] = population_id
    row["measured_month"] = dt.date.fromisoformat(f"{month}-01")
    row["observed_domains"] = observed
    row["total_entities"] = observed
    return row


def test_同じ月の他の母集団を消さない(tmp_path):
    """gold のパスは母集団を含まないが、行は population_id を持ち、
    P8 は全母集団を縦に積んで出す。**月に複数の母集団を置ける構造なのに、
    書き込みがファイルを丸ごと置き換えていた。**

    国内を回すと同じ月の米国が理由も残さず消えていた。
    """
    from mailauth.contracts import STATS_OVERALL_ARROW_SCHEMA, STATS_OVERALL_SORT_KEYS
    from mailauth.io import write_parquet
    from mailauth.manifest import RunManifest
    from mailauth.p7_aggregate.runner import _merge_other_populations

    path = tmp_path / "stats_overall.parquet"
    write_parquet(
        [_gold_row("us-all-listed", observed=1553)],
        path,
        STATS_OVERALL_ARROW_SCHEMA,
        sort_keys=STATS_OVERALL_SORT_KEYS,
    )

    manifest = RunManifest(phase="p7_aggregate", run_id="2026-09", out_dir=tmp_path)
    merged = _merge_other_populations(
        [_gold_row("jp-all-listed", observed=3400)],
        path,
        manifest,
        what="stats_overall",
    )

    ids = sorted(str(r["population_id"]) for r in merged)
    assert ids == ["jp-all-listed", "us-all-listed"]
    assert any(w["code"] == "GOLD_OTHER_POPULATIONS_KEPT" for w in manifest.to_dict()["warnings"])


def test_同じ母集団を回し直すと自分の行だけ差し替わる(tmp_path):
    """冪等であること（原則6）。行が二重に積み上がってはいけない。"""
    from mailauth.contracts import STATS_OVERALL_ARROW_SCHEMA, STATS_OVERALL_SORT_KEYS
    from mailauth.io import write_parquet
    from mailauth.manifest import RunManifest
    from mailauth.p7_aggregate.runner import _merge_other_populations

    path = tmp_path / "stats_overall.parquet"
    write_parquet(
        [_gold_row("jp-all-listed", observed=1)],
        path,
        STATS_OVERALL_ARROW_SCHEMA,
        sort_keys=STATS_OVERALL_SORT_KEYS,
    )

    merged = _merge_other_populations(
        [_gold_row("jp-all-listed", observed=3400)],
        path,
        RunManifest(phase="p7_aggregate", run_id="2026-09", out_dir=tmp_path),
        what="stats_overall",
    )
    assert len(merged) == 1
    assert merged[0]["observed_domains"] == 3400


def test_既存ファイルが無ければそのまま書く(tmp_path):
    from mailauth.manifest import RunManifest
    from mailauth.p7_aggregate.runner import _merge_other_populations

    rows = [_gold_row("jp-all-listed")]
    merged = _merge_other_populations(
        rows,
        tmp_path / "does-not-exist.parquet",
        RunManifest(phase="p7_aggregate", run_id="2026-09", out_dir=tmp_path),
        what="stats_overall",
    )
    assert merged == rows


# ===========================================================================
# 起点ドメインが取れなかった企業を分母の外に出したまま黙らない
#
# **サイトは「企業 3,818 社」と出しながら、実際に測れたのはその半分だった**
# （2026-09 実測）。total_entities は母集団の社数で、そのうち何社が計測に
# 現れたかは別に数えないと分からない。原則5 が公開物の入口で破れていた。


def test_計測に現れた企業数を数えている():
    rows = [
        _row(domain_id="d:1", entity_id="jp:1"),
        _row(domain_id="d:2", entity_id="jp:1"),  # 同じ企業の2本目は数えない
        _row(domain_id="d:3", entity_id="jp:2"),
    ]
    stats = aggregate(
        rows, measured_month=MONTH, population_id=POP, total_entities=5
    )
    assert stats.total_entities == 5, "母集団の社数は縮めない"
    assert stats.entities_with_domains == 2
    # 差の3社が「測ったことになっていた」企業
    assert stats.total_entities - stats.entities_with_domains == 3


def test_観測できなかった企業も計測には現れている():
    """**SERVFAIL は「起点が無い」とは別の欠け方である。**

    候補ドメインはあって、引いたが答えが返らなかった企業を「一度も現れて
    いない」に混ぜると、二つの違う問題が一つの数字に潰れる。
    """
    rows = [
        _row(domain_id="d:1", entity_id="jp:1", observed=True),
        _row(domain_id="d:2", entity_id="jp:2", observed=False),
    ]
    stats = aggregate(
        rows, measured_month=MONTH, population_id=POP, total_entities=2
    )
    assert stats.observed_domains == 1
    assert stats.entities_with_domains == 2, (
        "観測できなかった企業を、起点が無い企業と同じ扱いにしている"
    )


def test_gold_の列に入っている():
    """公開データセットに出ていなければ、読み手には届かない。"""
    from mailauth.contracts import (
        STATS_BY_SECTOR_ARROW_SCHEMA,
        STATS_OVERALL_ARROW_SCHEMA,
    )

    assert "entities_with_domains" in STATS_OVERALL_ARROW_SCHEMA.names
    assert "entities_with_domains" in STATS_BY_SECTOR_ARROW_SCHEMA.names


def test_前月比と変更履歴が追っている():
    from mailauth.changelog import TRACKED_METRICS
    from mailauth.p7_aggregate.delta import diff_stats

    assert "entities_with_domains" in TRACKED_METRICS

    now = aggregate(
        [_row(entity_id="jp:1")], measured_month=MONTH, population_id=POP, total_entities=9
    )
    before = aggregate([], measured_month=MONTH, population_id=POP, total_entities=9)
    assert diff_stats(now, before)["entities_with_domains"] == 1


def test_subdomains_are_counted_apart_and_never_enter_the_denominator():
    """**分母は apex で閉じている**（BACKLOG 14、運営者の判断は「別枠」）。

    サブドメインを混ぜるとドメイン数が増え、前月との比較が効かなくなる ──
    母集団を変えて計測し直すのと同じことになる。
    """
    stats = _agg(
        [
            _row(domain_id="d:1", entity_id="jp:1", spf_present=True, dmarc_present=True),
            # 実際のメールがここにある（avex の av.avex.co.jp に相当）
            _row(
                domain_id="d:2",
                entity_id="jp:1",
                is_apex=False,
                spf_present=True,
                dmarc_present=True,
                effective_7489="none",
            ),
            _row(
                domain_id="d:3",
                entity_id="jp:2",
                is_apex=False,
                dmarc_present=True,
                effective_7489="reject",
            ),
        ]
    )
    # apex は1件だけ。**サブドメインは分母に入らない**
    assert stats.total_domains == 1
    assert stats.observed_domains == 1
    assert stats.spf_adopted_domains == 1
    assert stats.dmarc_adopted_domains == 1
    assert stats.entities_with_domains == 1

    # サブドメインは別枠で全部出る
    assert stats.subdomains_measured == 2
    assert stats.subdomains_observed == 2
    assert stats.subdomains_with_own_dmarc == 2
    assert stats.subdomains_dmarc_enforced == 1
    assert stats.entities_with_subdomain_mail == 2


def test_facts_without_the_is_apex_column_are_treated_as_apex():
    """過去の run には列が無い。**無い列を「サブドメイン」と読まない。**

    False を既定にすると、前月のドメインが丸ごと分母から消えて
    採用率が跳ね上がる。
    """
    from mailauth.p7_aggregate.metrics import DomainRow

    assert DomainRow.from_fact({"domain_id": "d:1", "entity_id": "jp:1"}).is_apex is True
    assert DomainRow.from_fact({"domain_id": "d:1", "is_apex": float("nan")}).is_apex is True
    assert DomainRow.from_fact({"domain_id": "d:1", "is_apex": False}).is_apex is False


def test_継承したポリシーもサブドメインの達成に数える():
    """**守られているのに未対応側に入る**のを止める（BACKLOG 14 の d）。

    自分の `_dmarc` を持たないサブドメインは、上位の `sp=` が効いている。
    """
    stats = _agg(
        [
            _row(domain_id="d:1", entity_id="jp:1"),
            # 自分のレコードは無いが、apex の sp=reject を継承している
            _row(
                domain_id="d:2",
                entity_id="jp:1",
                is_apex=False,
                dmarc_present=False,
                effective_7489=None,
                applied_7489="reject",
            ),
            # 継承元が無く、本当に何も効いていない
            _row(
                domain_id="d:3",
                entity_id="jp:2",
                is_apex=False,
                dmarc_present=False,
                effective_7489=None,
                applied_7489=None,
            ),
        ]
    )
    assert stats.subdomains_measured == 2
    assert stats.subdomains_dmarc_enforced == 1
    assert stats.subdomains_inherited_policy == 1
    # 自分の DMARC を持つ数は増えない。**継承と自前を混ぜない**
    assert stats.subdomains_with_own_dmarc == 0


def test_applied_が無い古い_run_は自分の値に落とす():
    """列が無いことを「効いていない」と読まない（原則5）。"""
    stats = _agg(
        [
            _row(
                domain_id="d:1",
                is_apex=False,
                dmarc_present=True,
                effective_7489="reject",
                applied_7489=None,
            )
        ]
    )
    assert stats.subdomains_dmarc_enforced == 1


# --------------------------------------------------------------------------
# 相手が落ちていた run で、既にある gold を小さく上書きしない
# --------------------------------------------------------------------------


def _p2_warns(*codes: str) -> None:
    """P2 の manifest を、指定の警告だけ持つ形で置く。"""
    from mailauth.manifest import MANIFEST_FILENAME
    from mailauth.paths import phase_dir

    path = phase_dir(RUN, "p2_candidates") / MANIFEST_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"warnings": [{"code": c, "message": "x"} for c in codes]}),
        encoding="utf-8",
    )


def _existing_gold(population_id: str, total_domains: int, month: str = "2026-08") -> None:
    from mailauth.contracts import STATS_OVERALL_ARROW_SCHEMA, STATS_OVERALL_SORT_KEYS

    row = _gold_row(population_id, month=month, observed=total_domains)
    row["total_domains"] = total_domains
    write_parquet(
        [row],
        gold_dir(month) / "stats_overall.parquet",
        STATS_OVERALL_ARROW_SCHEMA,
        sort_keys=STATS_OVERALL_SORT_KEYS,
    )


def _codes(result) -> set[str]:
    return {w["code"] for w in result["warnings"]}


def test_相手が落ちていた_run_で既にある_gold_を小さく上書きしない():
    """2026-10-13 の国内は crt.sh が落ちたまま回り、分母が 3,386 → 3,198 に
    縮んだまま公開された。P2 は CT_UPSTREAM_UNAVAILABLE と正しく書いて
    いたが、**後ろの工程はそれを読んでいなかった。**
    """
    from mailauth.p7_aggregate import DegradedRunError

    ids = _write_entities({"1": 8, "2": 6})
    _write_facts(ids)
    _existing_gold(POP, total_domains=20)
    _p2_warns("CT_UPSTREAM_UNAVAILABLE")

    with pytest.raises(DegradedRunError, match=r"20 → 14"):
        run_p7(run_id=RUN)
    # **書いていない。** 前の数字がそのまま残る
    assert _gold("stats_overall.parquet").iloc[0]["total_domains"] == 20


def test_相手が落ちていても_初めての月は警告付きで出す():
    """止めるのは「もっと良い数字が既にある」ときだけ。何も出ないよりよい。"""
    ids = _write_entities({"1": 8, "2": 6})
    _write_facts(ids)
    _p2_warns("CT_UPSTREAM_UNAVAILABLE")

    result = run_p7(run_id=RUN)
    assert "GOLD_FROM_DEGRADED_RUN" in _codes(result)
    assert _gold("stats_overall.parquet").iloc[0]["total_domains"] == 14


def test_相手が落ちていても_分母が増えるなら書く():
    """キャッシュが積み上がった流し直しは、前より良い。"""
    ids = _write_entities({"1": 8, "2": 6})
    _write_facts(ids)
    _existing_gold(POP, total_domains=10)
    _p2_warns("CT_UPSTREAM_UNAVAILABLE")

    result = run_p7(run_id=RUN)
    assert "GOLD_FROM_DEGRADED_RUN" in _codes(result)
    assert _gold("stats_overall.parquet").iloc[0]["total_domains"] == 14


def test_相手が落ちていなければ_分母が減っても書く():
    """**減ったこと自体は誤りではない**（上場廃止もある）。"""
    ids = _write_entities({"1": 8, "2": 6})
    _write_facts(ids)
    _existing_gold(POP, total_domains=20)
    _p2_warns()

    result = run_p7(run_id=RUN)
    assert "GOLD_FROM_DEGRADED_RUN" not in _codes(result)
    assert _gold("stats_overall.parquet").iloc[0]["total_domains"] == 14


def test_相手が落ちていても_他の母集団の分母とは比べない():
    """同じ月の米国が 6,000 ドメインでも、国内の 14 は縮んだのではない。"""
    ids = _write_entities({"1": 8, "2": 6})
    _write_facts(ids)
    _existing_gold("us-all-listed", total_domains=6000)
    _p2_warns("CT_UPSTREAM_UNAVAILABLE")

    result = run_p7(run_id=RUN)
    overall = _gold("stats_overall.parquet")
    assert sorted(overall["population_id"]) == [POP, "us-all-listed"]
    assert "GOLD_FROM_DEGRADED_RUN" in _codes(result)


def test_相手が落ちていて前の月より小さいなら_公開しない印を付ける():
    """**新しい月は「既にある gold」が無いので、上の判定に掛からない。**

    crt.sh が何週間も落ちていると、CT 由来の候補が無いまま次の月が公開され、
    前月比に「減った」が出る（運営者の判断で公開しない、2026-10-31）。
    gold は書く ── 数字は成果物で見られる。止めるのはワークフローのコミット。
    """
    ids = _write_entities({"1": 8, "2": 6})
    _write_facts(ids)
    _existing_gold(POP, total_domains=20, month="2026-06")
    _existing_gold(POP, total_domains=18, month="2026-07")
    _p2_warns("CT_UPSTREAM_UNAVAILABLE")

    result = run_p7(run_id=RUN)
    warning = next(w for w in result["warnings"] if w["code"] == "GOLD_BELOW_PREVIOUS_MONTH")
    # **前にある月のうち、いちばん新しい月と比べる**
    assert "18 → 14" in warning["message"] and "2026-07" in warning["message"]
    assert _gold("stats_overall.parquet").iloc[0]["total_domains"] == 14


def test_前の月より小さくても_相手が落ちていなければ印を付けない():
    """**減ったこと自体は誤りではない**（上場廃止もある）。"""
    ids = _write_entities({"1": 8, "2": 6})
    _write_facts(ids)
    _existing_gold(POP, total_domains=20, month="2026-07")
    _p2_warns()

    assert "GOLD_BELOW_PREVIOUS_MONTH" not in _codes(run_p7(run_id=RUN))


def test_相手が落ちていても_前の月以上なら印を付けない():
    ids = _write_entities({"1": 8, "2": 6})
    _write_facts(ids)
    _existing_gold(POP, total_domains=14, month="2026-07")
    _p2_warns("CT_UPSTREAM_UNAVAILABLE")

    assert "GOLD_BELOW_PREVIOUS_MONTH" not in _codes(run_p7(run_id=RUN))


def test_前の月と比べるのは同じ母集団だけ_後の月とは比べない():
    ids = _write_entities({"1": 8, "2": 6})
    _write_facts(ids)
    _existing_gold("us-all-listed", total_domains=6000, month="2026-07")
    _existing_gold(POP, total_domains=99, month="2026-09")
    _p2_warns("CT_UPSTREAM_UNAVAILABLE")

    assert "GOLD_BELOW_PREVIOUS_MONTH" not in _codes(run_p7(run_id=RUN))


# --------------------------------------------------------------------------
# 母集団から外した事業会社でないもの（SPAC・ファンド・ETF）
# --------------------------------------------------------------------------


def _write_excluded(rows: list[dict]) -> None:
    from mailauth.contracts import EXCLUDED_ENTITY_ARROW_SCHEMA

    write_parquet(
        rows,
        phase_output(RUN, "p1_population", "excluded_entities.parquet"),
        EXCLUDED_ENTITY_ARROW_SCHEMA,
    )


def test_外した社数を全社統計に出し_一覧を_gold_に写す():
    """**外した会社は名前と理由を示す**（運営者の判断、2026-10-21）。

    `total_entities` には入れない。入れると、測らないと決めた会社が
    「起点なし」として率を下げる。
    """
    ids = _write_entities({"1": 8, "2": 6})
    _write_facts(ids)
    _write_excluded(
        [
            {
                "population_id": POP,
                "run_id": RUN,
                "cik": "1",
                "ticker": "SPAC",
                "name": "Example SPAC Corp",
                "exchange": "NYSE",
                "sic": "6770",
                "reason": "spac",
            },
            {
                "population_id": POP,
                "run_id": RUN,
                "cik": "2",
                "ticker": "FND",
                "name": "Example Fund",
                "exchange": "NYSE",
                "sic": None,
                "reason": "registered_fund",
            },
        ]
    )

    run_p7(run_id=RUN)

    row = _gold("stats_overall.parquet").iloc[0]
    assert row["total_entities"] == 14
    assert row["excluded_non_operating"] == 2
    excluded = _gold("excluded_entities.parquet")
    assert sorted(excluded["name"]) == ["Example Fund", "Example SPAC Corp"]
    # **測定値は持たない**（名前と理由だけ）
    assert set(excluded.columns) == {
        "population_id",
        "run_id",
        "cik",
        "ticker",
        "name",
        "exchange",
        "sic",
        "reason",
    }


def test_外した一覧が無い母集団は0社():
    ids = _write_entities({"1": 8})
    _write_facts(ids)
    run_p7(run_id=RUN)
    assert _gold("stats_overall.parquet").iloc[0]["excluded_non_operating"] == 0


# ---------------------------------------------------------------------------
# MTA-STS の mode（BACKLOG 19）
# ---------------------------------------------------------------------------


def test_MTA_STS_の_mode_ごとに数える():
    rows = [
        _row(domain_id="d:1", mta_sts_present=True, mta_sts_mode="enforce",
             mta_sts_policy_status="ok"),
        _row(domain_id="d:2", entity_id="jp:2", mta_sts_present=True,
             mta_sts_mode="testing", mta_sts_policy_status="ok"),
        _row(domain_id="d:3", entity_id="jp:3", mta_sts_present=True,
             mta_sts_policy_status="redirect"),
        _row(domain_id="d:4", entity_id="jp:4", mta_sts_present=True,
             mta_sts_mode="enforce", mta_sts_policy_status="ok",
             mta_sts_mx_mismatch=True),
    ]
    stats = _agg(rows, total_entities=4)
    assert stats.mta_sts_domains == 4
    assert stats.mta_sts_enforce_domains == 2
    assert stats.mta_sts_testing_domains == 1
    assert stats.mta_sts_unusable_domains == 1
    assert stats.mta_sts_mx_mismatch_domains == 1


def test_ポリシーを取っていない月は_0_ではなく空():
    """**0 と書くと「enforce が無い」と読める。** 取っていないなら出さない。"""
    stats = _agg([_row(mta_sts_present=True)], total_entities=1)
    assert stats.mta_sts_domains == 1
    assert stats.mta_sts_enforce_domains is None
    assert stats.mta_sts_unusable_domains is None


def test_MTA_STS_が1つも無ければ_0_でよい():
    stats = _agg([_row()], total_entities=1)
    assert stats.mta_sts_enforce_domains == 0


# ---------------------------------------------------------------------------
# rua の外部宛先の認可（BACKLOG 38）
# ---------------------------------------------------------------------------


def test_rua_の外部宛先の認可を数える():
    """**引けなかったもの（None）は「認可されていない」に入れない**（原則5）。"""
    rows = [
        _row(domain_id="d:1", dmarc_present=True, rua_external=True, rua_authorized=True),
        _row(domain_id="d:2", entity_id="jp:2", dmarc_present=True, rua_external=True,
             rua_authorized=False),
        _row(domain_id="d:3", entity_id="jp:3", dmarc_present=True, rua_external=True,
             rua_authorized=None),
        _row(domain_id="d:4", entity_id="jp:4", dmarc_present=True, rua_external=True,
             rua_authorized=False, rua_domain_unregistered=True),
        _row(domain_id="d:5", entity_id="jp:5", dmarc_present=True, rua_external=False),
    ]
    stats = _agg(rows, total_entities=5)
    assert stats.rua_external_domains == 4
    assert stats.rua_unauthorized_domains == 2
    assert stats.rua_unregistered_domains == 1


def test_rua_の三値は欠損を_False_にしない():
    from mailauth.p7_aggregate.metrics import DomainRow

    row = DomainRow.from_fact(
        {"domain_id": "d:1", "rua_external": True, "rua_authorized": float("nan")}
    )
    assert row.rua_authorized is None


def test_SPF_の_all_の修飾子を数える():
    """`all` だけ（修飾子の省略）は `+all`。v=spf1 が2つあるものは数えない。"""
    rows = [
        _row(domain_id="d:1", spf_present=True, spf_all_qualifier="-"),
        _row(domain_id="d:2", spf_present=True, spf_all_qualifier="~"),
        _row(domain_id="d:3", spf_present=True, spf_all_qualifier="~"),
        _row(domain_id="d:4", spf_present=True, spf_all_qualifier="?"),
        _row(domain_id="d:5", spf_present=True, spf_all_qualifier="+"),
        _row(domain_id="d:6", spf_present=True, spf_all_qualifier=None),
        _row(domain_id="d:7", spf_present=True, spf_all_qualifier=None,
             spf_error="multiple_records"),
        _row(domain_id="d:8", spf_present=False),
        _row(domain_id="d:9", is_apex=False, spf_present=True, spf_all_qualifier="+"),
    ]
    s = _agg(rows)
    assert (s.spf_all_fail_domains, s.spf_all_softfail_domains, s.spf_all_neutral_domains,
            s.spf_all_pass_domains, s.spf_all_missing_domains) == (1, 2, 1, 1, 1)


def test_SPF_の_all_は_fact_から読む():
    from mailauth.p7_aggregate.metrics import DomainRow

    row = DomainRow.from_fact({"domain_id": "d:1", "spf_present": True,
                               "spf_all_qualifier": float("nan")})
    assert row.spf_all_qualifier is None
    row = DomainRow.from_fact({"domain_id": "d:1", "spf_present": True,
                               "spf_all_qualifier": "+"})
    assert row.spf_all_qualifier == "+"


def test_無効な_DMARC_を数える():
    """2つある・p= が無いか不正は、公開しているの内数として別に数える。"""
    rows = [
        _row(domain_id="d:1", dmarc_present=True, dmarc_p="reject"),
        _row(domain_id="d:2", dmarc_present=True, dmarc_p=None, dmarc_multiple_records=True),
        _row(domain_id="d:3", dmarc_present=True, dmarc_p="ninguno"),
        _row(domain_id="d:4", dmarc_present=True, dmarc_p=None),
        _row(domain_id="d:5", dmarc_present=False, dmarc_p=None),
        _row(domain_id="d:6", is_apex=False, dmarc_present=True, dmarc_p=None),
    ]
    s = _agg(rows)
    assert s.dmarc_adopted_domains == 4
    assert s.dmarc_invalid_domains == 3


def test_DKIM_の鍵の長さを最も短い鍵で分ける():
    rows = [
        _row(domain_id="d:1", dkim_status="detected", dkim_min_key_bits=2048),
        _row(domain_id="d:2", dkim_status="detected", dkim_min_key_bits=1024),
        _row(domain_id="d:3", dkim_status="detected", dkim_min_key_bits=512),
        _row(domain_id="d:4", dkim_status="detected", dkim_min_key_bits=None),
        _row(domain_id="d:5", dkim_status="not_found_in_known_selectors"),
        _row(domain_id="d:6", is_apex=False, dkim_status="detected", dkim_min_key_bits=512),
    ]
    s = _agg(rows)
    assert (s.dkim_key_2048_domains, s.dkim_key_1024_domains, s.dkim_key_short_domains) == (
        1, 1, 1,
    )


def test_DKIM_の鍵の長さは配列から最小を読む():
    import numpy as np

    from mailauth.p7_aggregate.metrics import DomainRow

    row = DomainRow.from_fact({"domain_id": "d:1", "dkim_key_bits": np.array([2048, 1024])})
    assert row.dkim_min_key_bits == 1024
    for empty in (None, []):
        row = DomainRow.from_fact({"domain_id": "d:1", "dkim_key_bits": empty})
        assert row.dkim_min_key_bits is None


def test_rua_の無い_DMARC_と_BIMI_の証明書を数える():
    import numpy as np

    from mailauth.p7_aggregate.metrics import DomainRow

    def fact(i, **kw):
        base = {"domain_id": f"d:{i}", "entity_id": f"jp:{i}", "is_apex": True,
                "observed": True}
        base.update(kw)
        return DomainRow.from_fact(base)

    rows = [
        fact(1, dmarc_present=True, dmarc_p="none", dmarc_rua=np.array(["a.example"])),
        fact(2, dmarc_present=True, dmarc_p="none", dmarc_rua=np.array([], dtype=object)),
        fact(3, dmarc_present=True, dmarc_p="reject", dmarc_rua=None),
        fact(4, dmarc_present=False, dmarc_rua=None),
        fact(5, bimi_present=True, bimi_has_vmc=True),
        fact(6, bimi_present=True, bimi_has_vmc=False),
    ]
    s = _agg(rows)
    assert (s.dmarc_no_rua_domains, s.dmarc_none_no_rua_domains) == (2, 1)
    assert (s.bimi_domains, s.bimi_vmc_domains) == (2, 1)


def test_大口送信者の要件のうち_DNS_で見られる部分を送信しているドメインで数える():
    from mailauth.contracts import DkimStatus

    full = dict(park_class=ParkClass.ACTIVE_SENDING, spf_present=True, dmarc_present=True,
                dmarc_p="none", dkim_status=DkimStatus.DETECTED)
    stats = _agg([
        _row(domain_id="d:1", **full),
        # SPF が2つある・上限を超える
        _row(domain_id="d:2", **{**full, "spf_error": "multiple_records"}),
        _row(domain_id="d:3", **{**full, "spf_total_exceeds": True}),
        # DKIM が見つからない
        _row(domain_id="d:4", **{**full, "dkim_status": DkimStatus.NOT_FOUND_IN_KNOWN_SELECTORS}),
        # DMARC が無効
        _row(domain_id="d:5", **{**full, "dmarc_p": "bogus"}),
        # 送信していないドメインは分母に入れない
        _row(domain_id="d:6", **{**full, "park_class": ParkClass.HARDENED_PARKED}),
    ])
    assert stats.sending_domains == 5
    assert (stats.bulk_spf_ok_domains, stats.bulk_dkim_domains, stats.bulk_dmarc_ok_domains,
            stats.bulk_ready_domains) == (3, 4, 4, 1)


def test_RFC_9989_のタグを数える():
    stats = _agg([
        _row(domain_id="d:1", dmarc_present=True, dmarc_p="none", dmarc_np="reject", dmarc_t="y"),
        _row(domain_id="d:2", dmarc_present=True, dmarc_p="none", dmarc_np="bogus", dmarc_t="n"),
        _row(domain_id="d:3", dmarc_present=False, dmarc_np="reject", dmarc_t="y"),
    ])
    assert (stats.dmarc_np_domains, stats.dmarc_testing_domains) == (1, 1)


def test_方針の移り変わりを同じドメインだけで数える():
    def f(d, policy, rua=None, observed=True):
        return {"domain_id": d, "observed": observed, "effective_7489": policy,
                "dmarc_rua": rua or []}

    prev = [f("a", "none"), f("b", "reject", ["mailto:x@r.example"]), f("c", None),
            f("d", "quarantine_partial"), f("e", "none"), f("g", "none")]
    cur = [f("a", "reject", ["mailto:x@r.example"]), f("b", "reject"), f("c", "none"),
           f("d", "none"), f("e", "none", observed=False), f("h", "reject")]
    result = delta_mod.compute(cur, prev)
    assert result.policy_transitions == {
        "none>reject": 1, "reject>reject": 1, "no_dmarc>none": 1, "quarantine>none": 1,
    }
    # quarantine_partial → none は後退（以前は DMARC 無しと同じ 0 に落ちて数えなかった）
    assert (result.policy_upgraded, result.policy_downgraded) == (2, 1)
    assert (result.rua_added, result.rua_removed) == (1, 1)


def test_rua_の雛形の宛先と_reject_かつ_rua_を数える():
    from mailauth.p7_aggregate.metrics import is_placeholder_domain

    assert is_placeholder_domain("example.com")
    assert is_placeholder_domain("mail.example.org")
    assert is_placeholder_domain("dmarc.test")
    assert not is_placeholder_domain("yourdomain.com")  # 登録されていることがある
    assert not is_placeholder_domain("rua.example-co.jp")
    def row(i, p, rua):
        return DomainRow.from_fact({"domain_id": f"d:{i}", "entity_id": f"jp:{i}",
                                    "is_apex": True, "observed": True, "dmarc_present": True,
                                    "dmarc_p": p, "dmarc_rua": rua})

    stats = _agg([
        row(1, "reject", ["r.example.jp"]),
        row(2, "reject", ["example.com"]),
        row(3, "reject", []),
        row(4, "none", ["example.net"]),
    ])
    assert (stats.rua_placeholder_domains, stats.reject_with_rua_domains) == (2, 1)


def test_会社ごとのメールに使っている証拠の段階():
    from mailauth.contracts import DkimStatus
    from mailauth.p7_aggregate.metrics import mail_evidence

    def r(e, d, **kw):
        base = dict(domain_id=d, entity_id=e)
        base.update(kw)
        return _row(**base)

    det = DkimStatus.DETECTED
    rows = [
        # 1社目：公式サイトには MX が無く、別のドメインで送受信・署名している
        r("jp:1", "d:1a", is_official=True),
        r("jp:1", "d:1b", mx_reachable=True, spf_sends=True, dkim_status=det),
        # 2社目：MX と SPF の送信元はあるが DKIM は見つからない
        r("jp:2", "d:2", is_official=True, mx_reachable=True, spf_sends=True),
        # 3社目：MX だけ
        r("jp:3", "d:3", is_official=True, mx_reachable=True),
        # 4社目：何も無い（SPF の送信元だけあっても MX が無ければ none）
        r("jp:4", "d:4", is_official=True, spf_sends=True),
    ]
    assert mail_evidence(rows) == {
        "signed": 1, "sending": 1, "receiving": 1, "none": 1, "off_site": 1,
        "sending_dkim_hint": 0,
    }


def test_MX_に宛先が無ければ受け取れるとしない():
    row = DomainRow.from_fact({"domain_id": "d:1", "entity_id": "jp:1", "is_apex": True,
                               "observed": True, "mx_present": True, "mx_unreachable": True,
                               "spf_present": True, "raw_spf": "v=spf1 ip4:192.0.2.1 -all"})
    assert row.mx_reachable is False
    assert row.spf_sends is True
    deny = DomainRow.from_fact({"domain_id": "d:2", "entity_id": "jp:2", "is_apex": True,
                                "observed": True, "spf_present": True, "raw_spf": "v=spf1 -all"})
    assert deny.spf_sends is False


def test_対応づけの根拠の区分は強いものを採る():
    from mailauth.p7_aggregate.metrics import ownership_tier

    assert ownership_tier(["site_link", "edinet_koukoku"]) == "company_stated"
    assert ownership_tier(["ct_org", "site_link"]) == "certificate"
    assert ownership_tier(["dmarc_rua"]) == "own_dns"
    assert ownership_tier(["site_link"]) == "web_link"
    assert ownership_tier(["common_label"]) == "other"
    assert ownership_tier([]) is None


def test_根拠_x_証拠の段階をドメインで数える():
    import json

    from mailauth.contracts import DkimStatus
    from mailauth.p7_aggregate.metrics import ownership_evidence
    from mailauth.p7_aggregate.runner import ownership_by_domain

    owners = ownership_by_domain([
        {"domain_id": "d:1", "evidence": json.dumps([
            {"type": "mx", "value": ["mx.example"]},
            {"type": "discovery", "value": "official_url"},
        ])},
        {"domain_id": "d:2", "evidence": json.dumps([{"type": "discovery", "value": "site_link"}])},
        {"domain_id": "d:3", "evidence": "壊れた JSON"},
    ])
    assert owners == {"d:1": "company_stated", "d:2": "web_link"}

    rows = [
        _row(domain_id="d:1", ownership="company_stated", mx_reachable=True, spf_sends=True,
             dkim_status=DkimStatus.DETECTED),
        _row(domain_id="d:2", ownership="web_link", mx_reachable=True),
        _row(domain_id="d:3"),
    ]
    got = json.loads(ownership_evidence(rows))
    assert got["company_stated"]["signed"] == 1
    assert got["web_link"]["receiving"] == 1
    assert sum(sum(v.values()) for v in got.values()) == 2
    assert ownership_evidence([_row(domain_id="d:9")]) is None


def test_見つけたサブドメインと_DMARC_で守られる数():
    from mailauth.p7_aggregate.runner import subdomain_coverage

    p3 = [
        {"domain_id": "a1", "entity_id": "jp:1", "domain": "example.co.jp", "is_apex": True},
        {"domain_id": "s1", "entity_id": "jp:1", "domain": "www.example.co.jp", "is_apex": False},
        {"domain_id": "s2", "entity_id": "jp:1", "domain": "mail.example.co.jp", "is_apex": False},
        {"domain_id": "a2", "entity_id": "jp:1", "domain": "brand.jp", "is_apex": True},
        {"domain_id": "s3", "entity_id": "jp:1", "domain": "shop.brand.jp", "is_apex": False},
        # 母集団の外
        {"domain_id": "s9", "entity_id": "us:9", "domain": "www.other.com", "is_apex": False},
    ]
    facts = [
        {"domain_id": "a1", "dmarc_present": True},
        {"domain_id": "a2", "dmarc_present": False},
    ]
    assert subdomain_coverage(p3, facts, {"jp:1"}) == (3, 2)


def test_DKIM_未検出のうち_domainkey_の配下に名前がある会社を内数で数える():
    from mailauth.p7_aggregate.metrics import mail_evidence

    rows = [
        _row(domain_id="d:1", entity_id="jp:1", mx_reachable=True, spf_sends=True,
             dkim_domainkey_exists=True),
        _row(domain_id="d:2", entity_id="jp:2", mx_reachable=True, spf_sends=True,
             dkim_domainkey_exists=False),
    ]
    got = mail_evidence(rows)
    assert (got["sending"], got["sending_dkim_hint"]) == (2, 1)
    assert _agg(rows).evidence_dkim_hint_entities == 1
    assert _agg([_row(domain_id="d:3", mx_reachable=True, spf_sends=True)]
                ).evidence_dkim_hint_entities is None


def test_P2_が落ちた_run_からは_gold_を作らない():
    """2026-12-04 の米国の再試行は P2 が EOFError で落ちたが、前の試行の P2 の
    出力が残っていたので P3〜P8 が回り、前の月より分母が小さい gold が
    公開された。**落ちた P2 は警告を書く前に止まるので、警告だけでは
    見分けられない。** manifest の status を見る。
    """
    from mailauth.manifest import MANIFEST_FILENAME
    from mailauth.p7_aggregate import TruncatedRunError
    from mailauth.paths import phase_dir

    ids = _write_entities({"1": 8, "2": 6})
    _write_facts(ids)
    _existing_gold(POP, total_domains=20)
    path = phase_dir(RUN, "p2_candidates") / MANIFEST_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"status": "failed", "error": "EOFError: EOF", "warnings": []}),
        encoding="utf-8",
    )

    with pytest.raises(TruncatedRunError, match="P2_FAILED"):
        run_p7(run_id=RUN)
    # **書いていない。** 前の数字がそのまま残る
    assert _gold("stats_overall.parquet").iloc[0]["total_domains"] == 20


def test_P2_が通っていれば_status_を理由に止めない():
    from mailauth.manifest import MANIFEST_FILENAME
    from mailauth.paths import phase_dir

    ids = _write_entities({"1": 8, "2": 6})
    _write_facts(ids)
    path = phase_dir(RUN, "p2_candidates") / MANIFEST_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"status": "partial", "warnings": []}), encoding="utf-8")

    run_p7(run_id=RUN)
    assert _gold("stats_overall.parquet").iloc[0]["total_domains"] == 14
