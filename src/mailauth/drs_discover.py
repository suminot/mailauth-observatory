"""DRS（WhoisXML API の Reverse WHOIS）で、まだ測っていないドメインを探して測る。

**月次計測（P1〜P8）とは別に回す。** 結果は公開の集計（gold）に混ぜない
（運営者の判断、2026-12-30：まず認証の内側にだけ出す）。月次計測の silver
（entities.parquet と facts.parquet）を読み、

1. 会社ごとに、社名（英字・日本語）の表記ゆれで登録組織名を完全一致で引く
2. 見つかった登録ドメインのうち、その会社でまだ測っていないものを残す
3. 残ったものの MX、SPF、DMARC を引く
4. 結果を暗号化して書く（明細の JSON と、認証の内側に置く HTML）

**ログと戻り値の要約には、社名とドメインの組を出さない。** WhoisXML の規約で、
取得したデータとその派生物は契約者の組織の外に出せない。公開リポジトリの
ログは誰でも読める。出すのは、引いた回数・使ったクレジット・誤りの種類だけ。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd

from .exclusions import ExclusionRegistry
from .normalize import etld_plus_one
from .records import (
    dmarc_tags,
    find_dmarc_records,
    find_spf_records,
    is_null_mx,
    join_txt_strings,
    spf_all_qualifier,
)
from .resolver import Resolver
from .sealed import write_sealed
from .whoisxml import OrgLookup, org_variants

#: 1社で測る新しいドメインの上限。ブランド保護で数千持つ会社がある。
#: 超えた分は数だけ残す（黙って捨てない）
DEFAULT_MAX_NEW_PER_ENTITY = 300

#: DRS を同時に何社ぶん待つか。投げる間隔（既定 10 回/秒）はクライアントが守る
LOOKUP_WORKERS = 8

#: DNS を同時に何本待つか。投げる間隔は Resolver の qps で全体に効く
DNS_WORKERS = 8


@dataclass
class DomainRow:
    entity_id: str
    company: str
    code: str
    sector: str
    domain: str
    matched_name: str
    #: yes / no / null（Null MX でメールを受けない宣言）/ unknown（引けなかった）
    mx: str = "unknown"
    #: none / -all / ~all / ?all / +all / other / unknown
    spf: str = "unknown"
    #: none / p=none / p=quarantine / p=reject / other / unknown
    dmarc: str = "unknown"


@dataclass
class EntityResult:
    entity_id: str
    company: str
    code: str
    sector: str
    names_tried: int = 0
    found: int = 0
    known: int = 0
    new: int = 0
    #: 上限を超えて測らなかった新しいドメインの数
    over_limit: int = 0
    truncated: bool = False
    errors: list[str] = field(default_factory=list)


@dataclass
class Summary:
    """**ログに出してよいものだけ。** 社名・ドメイン・見つかった数は入れない。"""

    population: str
    month: str
    entities_total: int = 0
    entities_searched: int = 0
    excluded_entities: int = 0
    previews: int = 0
    purchases: int = 0
    lookups_from_cache: int = 0
    errors_by_kind: dict[str, int] = field(default_factory=dict)
    stopped: str | None = None
    out_of_time: bool = False
    elapsed_sec: float = 0.0


def _domain_id(entity_id: str, domain: str) -> str:
    """P3 と同じ作り方（p3_domains.runner.domain_id）。facts と突き合わせる。"""
    digest = hashlib.sha256(f"{entity_id}|{domain}".encode()).hexdigest()
    return f"d:{digest[:16]}"


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value != value:  # NaN
        return ""
    return str(value).strip()


def _list(value) -> list[str]:
    if value is None or isinstance(value, (str, float)):
        return []
    try:
        return [str(v) for v in value if v]
    except TypeError:
        return []


def active_entities(
    entities: pd.DataFrame, excluded: ExclusionRegistry | None
) -> tuple[pd.DataFrame, int]:
    """測る会社。重複・非活動・**除外の申し出があった会社**は引かない。"""
    df = entities
    if "status" in df.columns:
        df = df[df["status"].astype(str) == "active"]
    if "is_duplicate_of" in df.columns:
        df = df[df["is_duplicate_of"].isna()]
    n_excluded = 0
    if excluded is not None and excluded.entity_ids:
        mask = df["entity_id"].astype(str).isin(excluded.entity_ids)
        n_excluded = int(mask.sum())
        df = df[~mask]
    return df.reset_index(drop=True), n_excluded


def measure(domain: str, resolver: Resolver) -> tuple[str, str, str]:
    """MX、SPF、DMARC を引いて、短い状態に丸める。"""
    mx_ans = resolver.query(domain, "MX")
    if not mx_ans.observed:
        mx = "unknown"
    elif not mx_ans.values:
        mx = "no"
    elif is_null_mx(mx_ans.values):
        mx = "null"
    else:
        mx = "yes"

    txt = resolver.query(domain, "TXT")
    if not txt.observed:
        spf = "unknown"
    else:
        records = find_spf_records([join_txt_strings(s) for s in txt.txt_strings])
        if not records:
            spf = "none"
        elif len(records) > 1:
            spf = "other"
        else:
            q = spf_all_qualifier(records[0])
            spf = f"{q}all" if q in ("-", "~", "?", "+") else "other"

    dm = resolver.query(f"_dmarc.{domain}", "TXT")
    if not dm.observed:
        dmarc = "unknown"
    else:
        records = find_dmarc_records([join_txt_strings(s) for s in dm.txt_strings])
        if not records:
            dmarc = "none"
        elif len(records) > 1:
            dmarc = "other"
        else:
            p = dmarc_tags(records[0]).get("p", "").strip().lower()
            dmarc = f"p={p}" if p in ("none", "quarantine", "reject") else "other"
    return mx, spf, dmarc


def run(
    entities: pd.DataFrame,
    facts: pd.DataFrame | None,
    *,
    population: str,
    month: str,
    lookup: Callable[[str], OrgLookup],
    resolver: Resolver,
    excluded: ExclusionRegistry | None = None,
    max_new_per_entity: int = DEFAULT_MAX_NEW_PER_ENTITY,
    deadline: float | None = None,
    limit: int | None = None,
    client_stats: Callable[[], dict] | None = None,
) -> tuple[list[EntityResult], list[DomainRow], Summary]:
    started = time.monotonic()
    summary = Summary(population=population, month=month)
    active, summary.excluded_entities = active_entities(entities, excluded)
    if limit:
        active = active.head(limit)
    summary.entities_total = len(active)

    measured: set[str] = set()
    if facts is not None and "domain_id" in facts.columns:
        measured = set(facts["domain_id"].astype(str))

    rows_in = [row for _, row in active.iterrows()]
    cache_hits = [0]
    stop_flag = threading.Event()

    def _search(row) -> tuple[EntityResult, dict[str, str]] | None:
        """1社ぶんを引く。**時間切れ・止まったあとは引かない**（None）。"""
        if stop_flag.is_set():
            return None
        if deadline is not None and time.monotonic() > deadline:
            return None
        res = EntityResult(
            entity_id=_text(row.get("entity_id")),
            company=_text(row.get("name")),
            code=_text(row.get("securities_code")) or _text(row.get("ticker")),
            sector=_text(row.get("common12_label")),
        )
        names: list[str] = []
        for column in ("name_en", "name"):
            for variant in org_variants(_text(row.get(column))):
                if variant not in names:
                    names.append(variant)
        hits: dict[str, str] = {}
        for term in names:
            found = lookup(term)
            res.names_tried += 1
            if found.from_cache:
                with lock:
                    cache_hits[0] += 1
            if found.error:
                res.errors.append(found.error_kind or "error")
                if found.error_kind in ("auth", "no_credits", "stopped"):
                    stop_flag.set()
                    break
                continue
            res.truncated = res.truncated or found.truncated
            for name in found.domains:
                apex = etld_plus_one(name)
                if apex and apex not in hits:
                    hits[apex] = term
        return res, hits

    lock = threading.Lock()
    # **会社ごとに並べて引く。** 1本ずつだと応答待ち（1回 0.5〜1 秒）が積み上がり、
    # 国内だけで7時間を超える見込みだった。投げる間隔はクライアントが全体で守る
    with ThreadPoolExecutor(max_workers=LOOKUP_WORKERS) as pool:
        searched = list(pool.map(_search, rows_in))
    summary.lookups_from_cache = cache_hits[0]

    results: list[EntityResult] = []
    pending: list[DomainRow] = []
    for row, item in zip(rows_in, searched, strict=True):
        if item is None:
            if not stop_flag.is_set():
                summary.out_of_time = True
            continue
        res, hits = item
        summary.entities_searched += 1
        results.append(res)
        if stop_flag.is_set():
            # 止まった回の結果は**一部しか引けていない**。測らずに返す
            continue
        official = _text(row.get("official_domain"))
        known = {d for d in (official, *_list(row.get("alt_domains"))) if d}
        fresh: list[tuple[str, str]] = []
        for apex, term in sorted(hits.items()):
            if excluded is not None and excluded.excludes(apex):
                continue
            res.found += 1
            if apex in known or _domain_id(res.entity_id, apex) in measured:
                res.known += 1
                continue
            fresh.append((apex, term))
        res.new = len(fresh)
        if len(fresh) > max_new_per_entity:
            res.over_limit = len(fresh) - max_new_per_entity
            fresh = fresh[:max_new_per_entity]
        for apex, term in fresh:
            pending.append(
                DomainRow(res.entity_id, res.company, res.code, res.sector, apex, term)
            )

    # DNS は最後にまとめて、応答待ちだけを重ねて引く
    def _one(item: DomainRow) -> DomainRow:
        item.mx, item.spf, item.dmarc = measure(item.domain, resolver)
        return item

    rows: list[DomainRow] = []
    if pending:
        with ThreadPoolExecutor(max_workers=DNS_WORKERS) as pool:
            rows = list(pool.map(_one, pending))

    if client_stats is not None:
        stats = client_stats()
        summary.previews = int(stats.get("previews", 0))
        summary.purchases = int(stats.get("purchases", 0))
        summary.errors_by_kind = dict(sorted((stats.get("errors_by_kind") or {}).items()))
        summary.stopped = stats.get("stopped")
    summary.elapsed_sec = round(time.monotonic() - started, 1)
    return results, rows, summary


# ---------------------------------------------------------------------------
# 書き出し（すべて暗号化）
# ---------------------------------------------------------------------------


def totals(results: Iterable[EntityResult], rows: Iterable[DomainRow]) -> dict[str, int]:
    """明細の中にだけ書く数字（ログには出さない）。"""
    results = list(results)
    rows = list(rows)
    return {
        "companies": len(results),
        "companies_with_new": sum(1 for r in results if r.new),
        "found": sum(r.found for r in results),
        "known": sum(r.known for r in results),
        "new": sum(r.new for r in results),
        "measured": len(rows),
        "new_with_mx": sum(1 for r in rows if r.mx == "yes"),
        "new_mx_no_dmarc": sum(1 for r in rows if r.mx == "yes" and r.dmarc == "none"),
        "new_enforced": sum(1 for r in rows if r.dmarc in ("p=quarantine", "p=reject")),
        "new_no_mail_defended": sum(
            1 for r in rows if r.mx in ("no", "null") and r.spf == "-all" and r.dmarc == "p=reject"
        ),
    }


_POP_LABEL = {
    "jp-all-listed": "日本の上場企業",
    "us-all-listed": "米国の上場企業",
    "jp-all-listed-group": "日本の上場企業のグループ会社",
}

_MX_LABEL = {"yes": "あり", "no": "なし", "null": "受けない宣言", "unknown": "引けず"}
_SPF_LABEL = {"none": "なし", "unknown": "引けず", "other": "その他"}
_DMARC_LABEL = {"none": "なし", "unknown": "引けず", "other": "その他"}


def render_html(results: list[EntityResult], rows: list[DomainRow], summary: Summary) -> str:
    t = totals(results, rows)
    pop = _POP_LABEL.get(summary.population, summary.population)
    by_entity: dict[str, list[DomainRow]] = {}
    for r in rows:
        by_entity.setdefault(r.entity_id, []).append(r)
    e = html.escape
    parts = [
        '<!doctype html><html lang="ja"><head><meta charset="utf-8">',
        '<meta name="robots" content="noindex, nofollow, noarchive, nosnippet">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>DRS で見つかった追加ドメイン（{e(pop)}・{e(summary.month)}）</title>",
        "<style>body{font-family:system-ui,sans-serif;max-width:64rem;margin:2rem auto;"
        "padding:0 1rem;line-height:1.6;color:#1d2330}"
        "table{border-collapse:collapse;width:100%;font-size:.9rem;"
        "font-variant-numeric:tabular-nums}"
        "th,td{border-bottom:1px solid #d9dde5;padding:.3rem .5rem;"
        "text-align:left}th{color:#4a5263;font-weight:600}details{margin:.4rem 0}"
        "summary{cursor:pointer}.note{color:#4a5263;font-size:.9rem}.warn{background:#fff6e0;"
        "padding:.6rem .8rem;border-radius:4px}dl{display:grid;grid-template-columns:auto 1fr;"
        "gap:.2rem 1rem}dt{color:#4a5263}</style></head><body>",
        "<h1>DRS で見つかった追加ドメイン</h1>",
        f"<p>{e(pop)}、{e(summary.month)} の計測で使った会社の一覧から"
        "引いた結果です。</p>",
        '<p class="warn"><b>組織の外に共有しないでください。</b>'
        "WhoisXML API（Domain Research Suite）のデータを使っており、"
        "規約で社内利用に限られています。</p>",
        "<h2>まとめ</h2><dl>",
        f"<dt>引いた会社</dt><dd>{t['companies']:,} 社</dd>",
        f"<dt>登録組織名が社名と一致したドメイン</dt><dd>{t['found']:,}</dd>",
        f"<dt>うち、すでに測っているもの</dt><dd>{t['known']:,}</dd>",
        "<dt>うち、まだ測っていないもの</dt>",
        f"<dd>{t['new']:,}（{t['companies_with_new']:,} 社）</dd>",
        f"<dt>今回 DNS を引いたもの</dt><dd>{t['measured']:,}</dd>",
        f"<dt>MX があるもの（メールを受けている）</dt><dd>{t['new_with_mx']:,}</dd>",
        f"<dt>MX があって DMARC が無いもの</dt><dd>{t['new_mx_no_dmarc']:,}</dd>",
        f"<dt>DMARC が隔離・拒否のもの</dt><dd>{t['new_enforced']:,}</dd>",
        "<dt>メールを使わず、送信しないことまで宣言しているもの</dt>",
        f"<dd>{t['new_no_mail_defended']:,}</dd>",
        "</dl>",
        "<h2>読むときの注意</h2><ul class=\"note\">",
        "<li>WHOIS の登録組織名が社名（表記ゆれを含む）と"
        "<b>完全に一致</b>したドメインです。"
        "同じ社名の別の会社が登録している可能性は残ります。</li>",
        "<li>多くは使っていない防衛用のドメインです。"
        "MX が無いものはメールを受けていません。"
        "ただし送信元として名乗られることはあるため、"
        "SPF の -all と DMARC の拒否で守れているかを見ています。</li>",
        "<li>WHOIS の公開を控えているドメイン（代理登録など）は見つかりません。</li>",
        "<li>ここでの数字は公開の集計には入れていません。</li>",
        "<li>状態は DNS を1回引いた結果です。引けなかったものは「引けず」としています。</li>",
        "</ul>",
        "<h2>会社ごと</h2>",
    ]
    for res in results:
        mine = by_entity.get(res.entity_id, [])
        if not res.new:
            continue
        label = f"{e(res.code)} {e(res.company)}" if res.code else e(res.company)
        extra = f"（ほか {res.over_limit:,} 件は数だけ）" if res.over_limit else ""
        parts.append(
            f"<details><summary>{label}：まだ測っていないもの {res.new:,} 件{extra}"
            f"<span class=\"note\">　{e(res.sector)}</span></summary>"
            "<table><thead><tr><th>ドメイン</th><th>MX</th><th>SPF</th><th>DMARC</th>"
            "<th>一致した登録組織名</th></tr></thead><tbody>"
        )
        for r in mine:
            parts.append(
                f"<tr><td>{e(r.domain)}</td><td>{e(_MX_LABEL.get(r.mx, r.mx))}</td>"
                f"<td>{e(_SPF_LABEL.get(r.spf, r.spf))}</td>"
                f"<td>{e(_DMARC_LABEL.get(r.dmarc, r.dmarc))}</td><td>{e(r.matched_name)}</td></tr>"
            )
        parts.append("</tbody></table></details>")
    stamp = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M UTC")
    parts.append(f'<p class="note">作成 {stamp}。DNS は誰でも引ける公開情報です。'
                 '<a href="../">一覧に戻る</a></p></body></html>')
    return "".join(parts)


def write_outputs(
    out_dir: Path,
    results: list[EntityResult],
    rows: list[DomainRow],
    summary: Summary,
    key: bytes,
) -> dict[str, Path]:
    """明細（JSON）と HTML を暗号化して書く。要約（ログ用）は平文で書く。"""
    stem = f"drs-{summary.population}-{summary.month}"
    detail = {
        "summary": asdict(summary),
        "totals": totals(results, rows),
        "entities": [asdict(r) for r in results],
        "rows": [asdict(r) for r in rows],
    }
    paths = {
        "detail": out_dir / f"{stem}.json.sealed",
        "html": out_dir / f"{stem}.html.sealed",
        "summary": out_dir / f"{stem}.summary.json",
    }
    write_sealed(paths["detail"], json.dumps(detail, ensure_ascii=False).encode("utf-8"), key)
    write_sealed(paths["html"], render_html(results, rows, summary).encode("utf-8"), key)
    paths["summary"].write_text(
        json.dumps(asdict(summary), ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return paths
