"""P7 集計の本体。

silver（facts + inferences）から gold を作る。**gold は Git にコミットする**
唯一の層なので、ここが公開物の内容を決める。したがって次を守る。

  - 採用率の分母は観測できたドメインだけ（原則5）
  - n<5 の業種セルは秘匿し、秘匿セルが1つになるなら2次秘匿を行う
  - 「消えた」と「取れなかった」を混同しない
  - `market_segment` は内部専用なので **gold には出さない**（DESIGN.md P1）
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from ..contracts import (
    EXCLUDED_ENTITY_ARROW_SCHEMA,
    EXCLUDED_ENTITY_SORT_KEYS,
    STATS_BY_SECTOR_ARROW_SCHEMA,
    STATS_BY_SECTOR_SORT_KEYS,
    STATS_OVERALL_ARROW_SCHEMA,
    STATS_OVERALL_SORT_KEYS,
    STATS_PLATFORM_ARROW_SCHEMA,
    STATS_PLATFORM_SORT_KEYS,
    SUPPRESSED_SECTOR_CODE,
    SUPPRESSED_SECTOR_LABEL,
    EntityStatus,
    SpecVersion,
    StatsBySector,
)
from ..io import read_parquet, write_parquet
from ..manifest import RunManifest
from ..normalize import etld_plus_one, normalize_securities_code
from ..p1_population.index_members import load_derived
from ..p3_domains.runner import domain_id as p3_domain_id
from ..paths import gold_dir, gold_root, month_date, phase_dir, phase_output, previous_run_id
from . import delta as delta_mod
from . import platform as platform_mod
from . import suppress
from .metrics import DomainRow, aggregate, ownership_tier, park_classes

PHASE = "p7_aggregate"
OVERALL_FILENAME = "stats_overall.parquet"
BY_SECTOR_FILENAME = "stats_by_sector.parquet"
PLATFORM_FILENAME = "stats_platform.parquet"
#: 母集団から外した事業会社でないもの（名前と理由）。P1 の出力をそのまま写す
EXCLUDED_FILENAME = "excluded_entities.parquet"
AGGREGATOR_VERSION = "1.0.0"

#: 現況の分母に入れる企業の状態。delisted（上場廃止）は入れない
ACTIVE_STATUSES = (EntityStatus.ACTIVE, EntityStatus.RENAMED)


class MissingInputError(RuntimeError):
    pass


class TruncatedRunError(RuntimeError):
    """**前の工程が途中でやめた run から gold を作らない。**"""


#: これが P2 に出ていたら、母集団の一部しか測っていない
TRUNCATION_WARNINGS = ("PHASE_BUDGET_EXCEEDED", "CANDIDATE_LIMIT_REACHED")


class DegradedRunError(RuntimeError):
    """**相手が落ちていた run で、既にある gold を小さく上書きしない。**"""


#: これが P2 に出ていたら、CT 由来の候補はキャッシュにあった分だけである。
#: 母集団は最後まで回っているので `TRUNCATION_WARNINGS` とは扱いが違う
#: CT_FETCH_BUDGET_SPENT は、相手ではなくこちらの持ち時間で CT を切った月。
#: 欠け方は同じなので、既にある gold を小さく上書きしないのも同じ
DEGRADATION_WARNINGS = ("CT_UPSTREAM_UNAVAILABLE", "CT_FETCH_BUDGET_SPENT")

#: P1 の補完が引けなかった印。公式サイトの欠けが増え、起点が無い企業は
#: P2 で候補ゼロになる。2026-11-02 の国内の流し直しは Wikidata の
#: StreamReset 1回で欠けが 405 → 1,021 社になり、そのまま公開しかけた
P1_DEGRADATION_WARNINGS = ("ENRICH_FAILED_WIKIDATA",)


def _phase_warning_codes(run_id: str, phase: str) -> list[str]:
    """その工程の manifest に出ている警告コード。manifest が無い・読めなければ空。"""
    from ..manifest import MANIFEST_FILENAME

    path = phase_dir(run_id, phase) / MANIFEST_FILENAME
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [str(w.get("code") or "") for w in data.get("warnings") or []]


def _p2_warning_codes(run_id: str) -> list[str]:
    return _phase_warning_codes(run_id, "p2_candidates")


def degraded_by(run_id: str) -> str | None:
    """P2 が「相手が落ちていた」、P1 が「補完を引けなかった」と書いていたら、
    その警告コードを返す。"""
    codes = _p2_warning_codes(run_id)
    found = next((c for c in codes if c in DEGRADATION_WARNINGS), None)
    if found:
        return found
    p1 = _phase_warning_codes(run_id, "p1_population")
    return next((c for c in p1 if c in P1_DEGRADATION_WARNINGS), None)


def shrinking_populations(new_rows: list[dict], existing_path: Path) -> list[str]:
    """既にある gold より `total_domains` が減る母集団。

    **減ったこと自体は誤りではない**（上場廃止もある）。止めるのは、
    減った理由が「相手が落ちていた」と分かっているときだけである ──
    呼ぶ側が `degraded_by` と組み合わせる。

    既存の値が無い（列が無い過去の gold・初めての月）母集団は比べない。
    """
    if not existing_path.is_file():
        return []
    frame = read_parquet(existing_path)
    if frame is None:
        return []
    before: dict[str, int] = {}
    for row in frame_records(frame):
        value = row.get("total_domains")
        if value is None or (isinstance(value, float) and value != value):
            continue
        before[str(row.get("population_id"))] = int(value)
    out = []
    for row in new_rows:
        pop = str(row.get("population_id"))
        new = row.get("total_domains")
        if pop in before and new is not None and int(new) < before[pop]:
            out.append(f"{pop}（{before[pop]:,} → {int(new):,} ドメイン）")
    return out


def previous_month_overall(month: str) -> Path | None:
    """`month` より前で、いちばん新しい月の gold の全体統計。無ければ None。

    **前月ではなく「前にある月」と比べる。** 公開しなかった月は gold に
    無いので、2026-11 の比較相手は 2026-09 になりうる。
    """
    import re

    root = gold_root()
    if not root.is_dir():
        return None
    pattern = re.compile(r"^month=(\d{4}-\d{2})$")
    earlier = sorted(
        m.group(1)
        for d in root.iterdir()
        if d.is_dir()
        and (m := pattern.match(d.name))
        and m.group(1) < month
        and (d / OVERALL_FILENAME).is_file()
    )
    return gold_dir(earlier[-1]) / OVERALL_FILENAME if earlier else None


def truncated_by(run_id: str) -> str | None:
    """P2 が途中でやめていたら、その警告コードを返す。

    **途中でやめた P2 の後ろで gold を作ると、それがそのまま公開される。**

    2026-10-13、P2 が持ち時間の見込みで 64 社でやめたあと、P3〜P8 が
    残った 50 ドメインで9月の国内データを作り直し、**3,198 ドメインの
    公開を 50 ドメインで上書きした。** P2 は「残りは『候補ゼロ』ではなく
    『まだ測っていない』」と正しく書いていたが、**後ろの工程は誰もそれを
    読んでいなかった。**

    ワークフローは `--limit` の実行の gold を入れないようにしていた
    （「50社だけ回した結果を母集団の数字として出さない」）。途中で
    やめた P2 は**暗黙の `--limit`** であって、同じ扱いにする。
    YAML ではなく gold を作るここで止めるのは、検査できるからである。
    """
    codes = _p2_warning_codes(run_id)
    found = next((c for c in codes if c in TRUNCATION_WARNINGS), None)
    if found:
        return found
    # **P2 そのものが落ちた run からも gold を作らない。** 落ちた P2 は
    # 警告を書く前に止まるので、上の警告だけでは見分けられない。
    #
    # 2026-12-04 の米国の再試行は P2 が EOFError で落ちたが、同じ run の
    # 前の試行の P2 の出力（CT を取り切れなかった候補）が残っていたので
    # P3〜P8 が回り、前の月より分母が小さい gold（9,739 → 8,992 ドメイン）
    # が公開された。前の試行では GOLD_BELOW_PREVIOUS_MONTH で止まっていた数字である
    if _phase_status(run_id, "p2_candidates") == "failed":
        return "P2_FAILED"
    return None


def _phase_status(run_id: str, phase: str) -> str | None:
    """その工程の manifest の status。manifest が無い・読めなければ None。"""
    from ..manifest import MANIFEST_FILENAME

    path = phase_dir(run_id, phase) / MANIFEST_FILENAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    status = data.get("status")
    return str(status) if status is not None else None


def _merge_other_populations(
    new_rows: list[dict],
    existing_path: Path,
    manifest: RunManifest,
    *,
    what: str,
) -> list[dict]:
    """同じ月の gold にある**他の母集団の行を残す。**

    gold のパスは `gold/month=YYYY-MM/` で母集団を含まない。行そのものは
    `population_id` を持ち、P8 は全母集団を縦に積んで出すので、**月に複数の
    母集団を置けることが前提の構造になっている。** それなのに書き込みが
    ファイルを丸ごと置き換えていたため、国内を回すと同じ月の米国が消えていた。

    自分の母集団の行だけを差し替える。同じ母集団を回し直せば自分の行が
    置き換わるだけなので、冪等性（原則6）も保たれる。

    **読めなかった既存ファイルを「無かった」ことにしない**（原則5）。
    黙って上書きすると、他の母集団の実績が理由も残さず消える。
    """
    if not existing_path.is_file():
        return new_rows

    mine = {r.get("population_id") for r in new_rows}
    try:
        frame = read_parquet(existing_path)
    except Exception as exc:  # pragma: no cover - 壊れた Parquet は再現が難しい
        frame = None
        manifest.add_warning(
            "GOLD_UNREADABLE",
            message=(
                f"既存の {what}（{existing_path}）を読めなかった: {exc}。"
                "**他の母集団の行が失われた可能性がある。** 必要なら該当母集団を回し直すこと"
            ),
        )
    if frame is None:
        return new_rows

    kept = [r for r in frame_records(frame) if r.get("population_id") not in mine]
    if kept:
        manifest.add_warning(
            "GOLD_OTHER_POPULATIONS_KEPT",
            count=len(kept),
            message=(
                "同じ月の gold にあった他の母集団の行を残した: "
                + ", ".join(sorted({str(r.get("population_id")) for r in kept}))
            ),
        )
    return new_rows + kept


def frame_records(frame) -> list[dict]:
    return frame.to_dict(orient="records")


def _rows_for_write(rows) -> list[dict]:
    """Pydantic モデルでも dict でも、population_id を読める形にそろえる。"""
    from pydantic import BaseModel

    return [r.model_dump() if isinstance(r, BaseModel) else dict(r) for r in rows]


def _rows(frame) -> list[dict]:
    if frame is None:
        return []
    return frame.to_dict(orient="records")


def _facts_for(run_id: str) -> list[dict] | None:
    frame = read_parquet(phase_output(run_id, "p5_parse", "facts.parquet"))
    return None if frame is None else _rows(frame)


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value != value:
        return None
    return str(value)


def subdomain_coverage(
    p3_rows: list[dict], facts: list[dict], members: set[str]
) -> tuple[int, int]:
    """見つけたサブドメインの数と、そのうち登録ドメインに DMARC があるものの数。

    **公開調査（TwoFive など）と比べるための数。** あちらはサブドメインまで
    数え、組織ドメインの DMARC を継承するので適用済みとみなしている。こちらの
    率の分母は主ドメインで閉じている（BACKLOG 14）ので、別に出す。
    """
    by_id = {str(f.get("domain_id")): f for f in facts}
    apex_dmarc: dict[tuple[str, str], bool] = {}
    for r in p3_rows:
        if r.get("is_apex") is False or str(r.get("entity_id")) not in members:
            continue
        f = by_id.get(str(r.get("domain_id"))) or {}
        apex_dmarc[(str(r.get("entity_id")), str(r.get("domain")))] = bool(f.get("dmarc_present"))
    found = covered = 0
    for r in p3_rows:
        if r.get("is_apex") is not False or str(r.get("entity_id")) not in members:
            continue
        found += 1
        apex = etld_plus_one(str(r.get("domain") or ""))
        if apex and apex_dmarc.get((str(r.get("entity_id")), apex)):
            covered += 1
    return found, covered


def ownership_by_domain(domains: list[dict]) -> dict[str, str]:
    """P3 の domains から domain_id -> 対応づけの根拠の区分。

    経路は P3 の `evidence`（JSON）の `type=discovery` に残っている。
    """
    out: dict[str, str] = {}
    for row in domains:
        try:
            evidence = json.loads(row.get("evidence") or "[]")
        except (TypeError, ValueError):
            continue
        methods = [e.get("value") for e in evidence
                   if isinstance(e, dict) and e.get("type") == "discovery"]
        tier = ownership_tier(methods)
        if tier and row.get("domain_id"):
            out[str(row["domain_id"])] = tier
    return out


def add_derived_populations(entities: dict[str, dict], derived, manifest=None) -> dict[str, int]:
    """親の母集団の会社のうち、一覧にある証券コードの会社に、派生の母集団の印を付ける。

    **計測し直さずに別の切り口で数える**（日経平均株価の構成銘柄など）。
    一覧と突き合わせた数が見込みと違えば警告する ── 一覧が古い・上場廃止・
    コードの読み違いのどれか。
    """
    matched: dict[str, int] = {}
    for d in derived:
        codes = d.codes()
        key = getattr(d, "match", "securities_code")
        n = 0
        for attrs in entities.values():
            if d.parent in attrs["population_ids"] and attrs.get(key) in codes:
                if d.id not in attrs["population_ids"]:
                    attrs["population_ids"] = [*attrs["population_ids"], d.id]
                n += 1
        matched[d.id] = n
        parent_present = any(d.parent in a["population_ids"] for a in entities.values())
        if manifest is not None and parent_present and d.expected_size and n != d.expected_size:
            manifest.add_warning(
                "DERIVED_POPULATION_SIZE",
                count=n,
                sample=[d.id],
                message=(
                    f"{d.id} の一覧（{len(codes)} 件）と突き合わせて {n} 社だった"
                    f"（見込み {d.expected_size}）。一覧が古いか、上場廃止・コードの違いがある"
                ),
            )
    return matched


def entity_index(entities: list[dict]) -> dict[str, dict]:
    """entity_id -> 集計に必要な属性だけ。

    `market_segment` は**意図的に持ち込まない**。内部の集計軸専用であり、
    gold に出してはいけない（DESIGN.md P1）。ここで落としておけば
    下流で誤って書き出すことがない。
    """
    out: dict[str, dict] = {}
    for row in entities:
        out[str(row.get("entity_id") or "")] = {
            "population_ids": list(row.get("population_ids") or []),
            "common12_code": _text(row.get("common12_code")),
            "common12_label": _text(row.get("common12_label")),
            "status": _text(row.get("status")) or EntityStatus.ACTIVE,
            "securities_code": normalize_securities_code(_text(row.get("securities_code"))),
            # グループ会社（BACKLOG 52）の親の証券コード。日経225 のグループを数える
            "parent_securities_code": normalize_securities_code(
                _text(row.get("parent_securities_code"))
            ),
            # 公式サイトのドメインの domain_id（P3 と同じ作り方）。メールが
            # 公式サイトと別のドメインにある会社を数えるため
            "official_domain_id": (
                p3_domain_id(str(row.get("entity_id") or ""), str(row.get("official_domain")))
                if _text(row.get("official_domain"))
                else None
            ),
        }
    return out


def run(
    run_id: str,
    *,
    dry_run: bool = False,
    threshold: int | None = None,
) -> dict[str, Any]:
    """P7 を実行し manifest の内容を返す。"""
    out_dir = phase_dir(run_id, PHASE)
    month = month_date(run_id)
    cell_threshold = threshold if threshold is not None else suppress.MIN_CELL_SIZE

    with RunManifest(
        run_id=run_id,
        phase=PHASE,
        out_dir=out_dir,
        tool_versions={"aggregator": AGGREGATOR_VERSION},
        params={"dry_run": dry_run, "min_cell_size": cell_threshold},
    ) as manifest:
        # **途中でやめた run から gold を作らない。** 作れば公開される
        truncation = truncated_by(run_id)
        if truncation:
            raise TruncatedRunError(
                f"{run_id} の P2 が途中でやめている・落ちている（{truncation}）。"
                "**母集団の一部しか測っていないので gold を作らない。** "
                "作ると、その一部が母集団の数字として公開される"
                "（2026-10-13 に 3,198 ドメインの公開が 50 ドメインで上書きされた）。"
                "同じ run_id で流し直して P2 を最後まで通すこと"
            )

        facts_frame = read_parquet(phase_output(run_id, "p5_parse", "facts.parquet"))
        if facts_frame is None:
            raise MissingInputError(
                f"{run_id} の facts.parquet がありません。先に p5-parse を実行してください"
            )
        entities_frame = read_parquet(phase_output(run_id, "p1_population", "entities.parquet"))
        if entities_frame is None:
            raise MissingInputError(
                f"{run_id} の entities.parquet がありません。先に p1-population を実行してください"
            )

        facts = _rows(facts_frame)
        entities = entity_index(_rows(entities_frame))
        add_derived_populations(entities, load_derived(), manifest)
        inferences = _rows(read_parquet(phase_output(run_id, "p6_infer", "inferences.parquet")))
        manifest.counts.input = len(facts)

        if not inferences:
            manifest.add_warning(
                "NO_INFERENCES",
                message=(
                    "inferences.parquet が無いためパークドメイン指標を集計していない。"
                    "先に p6-infer を実行すると parked_* が埋まる"
                ),
            )

        parks = park_classes(inferences)
        p3_rows = _rows(read_parquet(phase_output(run_id, "p3_domains", "domains.parquet")))
        owners = ownership_by_domain(p3_rows)
        rows: list[DomainRow] = []
        orphan_entity_ids: set[str] = set()
        for fact in facts:
            row = DomainRow.from_fact(fact)
            row.park_class = parks.get(row.domain_id)
            row.ownership = owners.get(row.domain_id)
            attrs = entities.get(row.entity_id)
            row.is_official = bool(attrs) and row.domain_id == attrs.get("official_domain_id")
            if row.entity_id not in entities:
                orphan_entity_ids.add(row.entity_id)
                continue
            rows.append(row)

        if orphan_entity_ids:
            manifest.add_warning(
                "DOMAIN_WITHOUT_ENTITY",
                count=len(orphan_entity_ids),
                sample=sorted(orphan_entity_ids)[:5],
                message=(
                    "entities.parquet に存在しない entity_id のドメインを集計から外した。"
                    "母集団と計測対象がずれている"
                ),
            )

        # -- 母集団ごとに集計 ------------------------------------------------
        by_population: dict[str, list[DomainRow]] = defaultdict(list)
        population_entities: dict[str, set[str]] = defaultdict(set)
        for entity_id, attrs in entities.items():
            if attrs["status"] not in ACTIVE_STATUSES:
                continue
            for population_id in attrs["population_ids"]:
                population_entities[population_id].add(entity_id)
        for row in rows:
            attrs = entities[row.entity_id]
            if attrs["status"] not in ACTIVE_STATUSES:
                continue
            for population_id in attrs["population_ids"]:
                by_population[population_id].append(row)

        if not population_entities:
            manifest.add_warning(
                "NO_POPULATION",
                message="population_ids を持つ企業がいないため集計できない",
            )

        # -- 前月・前々月 ----------------------------------------------------
        prev_run = previous_run_id(run_id)
        prev_facts = _facts_for(prev_run)
        older_facts = _facts_for(previous_run_id(prev_run))
        prev_entities_frame = read_parquet(
            phase_output(prev_run, "p1_population", "entities.parquet")
        )
        prev_entity_ids = (
            {str(r.get("entity_id")) for r in _rows(prev_entities_frame)}
            if prev_entities_frame is not None
            else None
        )

        overall_rows = []
        sector_rows: list[StatsBySector] = []
        platform_rows = []
        suppressed_total = 0
        deltas: dict[str, dict] = {}

        # **母集団から外した事業会社でないもの。** 測定値は持たない。
        # 名前と理由を gold に写して公開する（運営者の判断、2026-10-21）
        excluded_frame = read_parquet(
            phase_output(run_id, "p1_population", EXCLUDED_FILENAME)
        )
        excluded_rows = _rows(excluded_frame)
        excluded_count: dict[str, int] = {}
        for row in excluded_rows:
            pid = str(row.get("population_id") or "")
            excluded_count[pid] = excluded_count.get(pid, 0) + 1

        for population_id in sorted(population_entities):
            members = population_entities[population_id]
            pop_rows = by_population.get(population_id, [])

            stats = aggregate(
                pop_rows,
                measured_month=month,
                population_id=population_id,
                total_entities=len(members),
                spec_version=SpecVersion.RFC7489,
            )

            stats.excluded_non_operating = excluded_count.get(population_id, 0)
            if p3_rows:
                found, covered = subdomain_coverage(p3_rows, facts, members)
                stats.subdomains_found = found
                stats.subdomains_found_dmarc = covered

            d = delta_mod.compute(
                [f for f in facts if str(f.get("entity_id")) in members],
                (
                    [f for f in prev_facts if str(f.get("entity_id")) in members]
                    if prev_facts is not None
                    else None
                ),
                before_previous=(
                    [f for f in older_facts if str(f.get("entity_id")) in members]
                    if older_facts is not None
                    else None
                ),
                current_entities=members,
                previous_entities=prev_entity_ids,
            )
            stats.delta_prev_month = d.to_json()
            deltas[population_id] = json.loads(d.to_json())
            overall_rows.append(stats)

            # **メール基盤・前段。** 分母は上の集計と同じものを渡す
            platform_rows.extend(
                platform_mod.aggregate_platform(
                    inferences,
                    measured_month=month,
                    population_id=population_id,
                    members=members,
                    observed_domains=stats.observed_domains,
                    observed_entities=stats.entities_with_domains,
                    threshold=cell_threshold,
                )
            )

            sector_rows.extend(
                _sectors(
                    population_id=population_id,
                    members=members,
                    rows=pop_rows,
                    entities=entities,
                    month=month,
                    threshold=cell_threshold,
                    manifest=manifest,
                )
            )

        suppressed_total = sum(1 for s in sector_rows if s.suppressed)
        manifest.counts.success = len(overall_rows) + len(sector_rows)
        manifest.set_breakdown(
            populations=sorted(population_entities),
            overall_rows=len(overall_rows),
            sector_rows=len(sector_rows),
            platform_rows=len(platform_rows),
            **platform_mod.summary(platform_rows),
            suppressed_sectors=suppressed_total,
            min_cell_size=cell_threshold,
            delta_prev_month=deltas,
            domains_aggregated=len(rows),
        )

        if prev_facts is None:
            manifest.add_warning(
                "NO_PREVIOUS_FACTS",
                message=f"前月 {prev_run} の facts が無いため差分を計算していない",
            )
        unobserved = sum(v.get("domains_unobserved_this_month", 0) for v in deltas.values())
        if unobserved:
            manifest.add_warning(
                "DOMAINS_UNOBSERVED",
                count=unobserved,
                message=(
                    "前月あったが今月観測できなかったドメイン。"
                    "**消滅ではない。** 差分では判定を保留している"
                ),
            )

        if dry_run:
            manifest.add_warning("DRY_RUN", message="dry_run のため出力を書いていない")
        else:
            target = gold_dir(run_id.split("-")[0] + "-" + run_id.split("-")[1])
            # **相手が落ちていた run で、既にある gold を小さく上書きしない。**
            #
            # 2026-10-13 の国内は crt.sh が落ちたまま回り、P2 は
            # CT_UPSTREAM_UNAVAILABLE と正しく書いたが、分母は 3,386 → 3,198 に
            # 縮んだまま公開された。**縮んだのは実態ではなく相手の都合である。**
            #
            # 初めての月は止めない ── 何も出ないより、警告付きで出るほうがよい。
            # 止めるのは「もっと良い数字が既にある」ときだけ
            degraded = degraded_by(run_id)
            if degraded:
                shrinking = shrinking_populations(
                    _rows_for_write(overall_rows), target / OVERALL_FILENAME
                )
                if shrinking:
                    raise DegradedRunError(
                        f"{run_id} は相手が落ちていた・引けなかった（{degraded}）。"
                        "**既にある gold より分母が小さくなるので上書きしない:** "
                        + "、".join(shrinking)
                        + "。縮んだのは実態ではなく、CT か補完を引けなかったためである。"
                        "相手が戻ってから同じ run_id で流し直すこと"
                    )
                manifest.add_warning(
                    "GOLD_FROM_DEGRADED_RUN",
                    message=(
                        f"P2 は相手が落ちていた（{degraded}）が、既にある gold より"
                        "分母が小さくならないので書いた。CT 由来の候補はキャッシュに"
                        "あった分だけである"
                    ),
                )
                # **前の月より小さいなら、公開しない**（運営者の判断、2026-10-31。
                # BACKLOG 10）。gold は書く ── 数字は成果物で見られる。公開を
                # 止めるのはワークフローのコミットで、この警告を読んで決める。
                #
                # 新しい月はいつも「既にある gold」が無いので、上の判定に
                # 掛からない。crt.sh が何週間も落ちていると、CT 由来の候補が
                # 無いまま次の月が公開され、前月比に「減った」が出る
                previous = previous_month_overall(target.name.removeprefix("month="))
                below = (
                    shrinking_populations(_rows_for_write(overall_rows), previous)
                    if previous is not None
                    else []
                )
                if below:
                    manifest.add_warning(
                        "GOLD_BELOW_PREVIOUS_MONTH",
                        count=len(below),
                        sample=below,
                        message=(
                            f"P2 は相手が落ちていた（{degraded}）うえ、前の月"
                            f"（{previous.parent.name.removeprefix('month=')}）より分母が"
                            "小さい: " + "、".join(below) + "。**公開しない**（数字は"
                            "成果物で見られる）。相手が戻ってから同じ run_id で流し直す"
                        ),
                    )
            meta = {
                "mailauth.phase": PHASE,
                "mailauth.run_id": run_id,
                "mailauth.min_cell_size": str(cell_threshold),
            }
            n1 = write_parquet(
                _merge_other_populations(
                    _rows_for_write(overall_rows),
                    target / OVERALL_FILENAME,
                    manifest,
                    what="stats_overall",
                ),
                target / OVERALL_FILENAME,
                STATS_OVERALL_ARROW_SCHEMA,
                sort_keys=STATS_OVERALL_SORT_KEYS,
                metadata=meta,
            )
            n2 = write_parquet(
                _merge_other_populations(
                    _rows_for_write(sector_rows),
                    target / BY_SECTOR_FILENAME,
                    manifest,
                    what="stats_by_sector",
                ),
                target / BY_SECTOR_FILENAME,
                STATS_BY_SECTOR_ARROW_SCHEMA,
                sort_keys=STATS_BY_SECTOR_SORT_KEYS,
                metadata=meta,
            )
            n3 = write_parquet(
                _merge_other_populations(
                    _rows_for_write(platform_rows),
                    target / PLATFORM_FILENAME,
                    manifest,
                    what="stats_platform",
                ),
                target / PLATFORM_FILENAME,
                STATS_PLATFORM_ARROW_SCHEMA,
                sort_keys=STATS_PLATFORM_SORT_KEYS,
                metadata=meta,
            )
            if excluded_frame is not None:
                write_parquet(
                    _merge_other_populations(
                        excluded_rows,
                        target / EXCLUDED_FILENAME,
                        manifest,
                        what="excluded_entities",
                    ),
                    target / EXCLUDED_FILENAME,
                    EXCLUDED_ENTITY_ARROW_SCHEMA,
                    sort_keys=EXCLUDED_ENTITY_SORT_KEYS,
                    metadata=meta,
                )
            # gold は out_dir の外（リポジトリ直下の gold/）に置くので絶対パスで記録する
            manifest.add_output(str(target / OVERALL_FILENAME), records=n1)
            manifest.add_output(str(target / BY_SECTOR_FILENAME), records=n2)
            manifest.add_output(str(target / PLATFORM_FILENAME), records=n3)

    return manifest.to_dict()


def _sectors(
    *,
    population_id: str,
    members: set[str],
    rows: list[DomainRow],
    entities: dict[str, dict],
    month,
    threshold: int,
    manifest: RunManifest,
) -> list[StatsBySector]:
    """業種別集計。n<threshold のセルは「その他」に束ねる。"""
    counts: dict[str, int] = defaultdict(int)
    labels: dict[str, str] = {}
    unmapped = 0
    for entity_id in members:
        code = entities[entity_id]["common12_code"]
        if not code:
            unmapped += 1
            continue
        counts[code] += 1
        labels.setdefault(code, entities[entity_id]["common12_label"] or code)

    if unmapped:
        manifest.add_warning(
            "COMMON12_UNMAPPED",
            count=unmapped,
            message=(
                "共通12分類が付いていない企業は業種別集計から外した。"
                "業種不明を1つの業種として扱うと分母が歪む"
            ),
        )

    if not counts:
        return []

    plan = suppress.plan(dict(counts), threshold=threshold)
    for note in plan.notes:
        manifest.add_warning("CELL_SUPPRESSED", message=note)

    if suppress.is_recoverable(dict(counts), plan.suppressed, threshold=threshold):
        # 受け入れ基準に反する。黙って出すと個社が逆算されうる
        manifest.add_warning(
            "SUPPRESSION_RECOVERABLE",
            message=(
                "秘匿後の値が合計から逆算できる状態になっている。"
                "業種軸をさらに粗くするか、公開を見送ること"
            ),
        )

    by_code: dict[str, list[DomainRow]] = defaultdict(list)
    for row in rows:
        code = entities[row.entity_id]["common12_code"]
        if code:
            by_code[code].append(row)

    out: list[StatsBySector] = []
    for code in plan.published:
        out.append(
            _sector_row(
                code=code,
                label=labels[code],
                population_id=population_id,
                rows=by_code.get(code, []),
                n_entities=counts[code],
                month=month,
                suppressed=False,
            )
        )

    if plan.suppressed:
        merged_rows = [r for code in plan.suppressed for r in by_code.get(code, [])]
        out.append(
            _sector_row(
                code=SUPPRESSED_SECTOR_CODE,
                label=SUPPRESSED_SECTOR_LABEL,
                population_id=population_id,
                rows=merged_rows,
                n_entities=sum(counts[code] for code in plan.suppressed),
                month=month,
                suppressed=True,
            )
        )
    return out


def _sector_row(
    *,
    code: str,
    label: str,
    population_id: str,
    rows: list[DomainRow],
    n_entities: int,
    month,
    suppressed: bool,
) -> StatsBySector:
    stats = aggregate(
        rows,
        measured_month=month,
        population_id=population_id,
        total_entities=n_entities,
        spec_version=SpecVersion.RFC7489,
    )
    return StatsBySector(
        **stats.model_dump(),
        common12_code=code,
        common12_label=label,
        n_entities=n_entities,
        suppressed=suppressed,
    )
