"""八工程の CLI（DESIGN.md 3.2）。

各フェーズは独立したサブコマンドとして実装する。前後のフェーズを知らず、
ファイルを入力にファイルを出力する（原則3）。

    mailauth p1-population --config configs/populations/jp-prime.yaml --run 2026-08
    mailauth p2-candidates --run 2026-08
    ...
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated

import typer

from . import PHASE_LABELS, PHASES, __version__
from .config import list_populations, offline_from_env
from .paths import default_run_id, list_run_ids, phase_dir, validate_run_id
from .stubs import PhaseNotImplementedError, not_implemented

app = typer.Typer(
    name="mailauth",
    help="Email DNS Monitor ── メール認証の月次観測。設計仕様は DESIGN.md を参照。",
    no_args_is_help=True,
    add_completion=False,
)

RunOption = Annotated[str, typer.Option("--run", help="実行ID。既定は当月（YYYY-MM）")]
LimitOption = Annotated[
    int | None,
    typer.Option("--limit", help="処理件数の上限。開発中の高速反復に使う"),
]
DryRunOption = Annotated[bool, typer.Option("--dry-run", help="出力を書かずに件数だけ確認する")]


def _offline(flag: bool) -> bool:
    """`--offline` は環境変数 `MAILAUTH_OFFLINE` でも立てられる。

    **プロセスの境界を越える手段が要る。** コンソール（画面2）はフェーズを
    subprocess で起動するし、検査もそれを通る。子プロセスの中では
    `tests/conftest.py` の遮断は効かない ── 別のプロセスだからである。

    実際これで CI が落ちた。起動のたびに `--offline` を足して回る形だと、
    **後から足された起動を必ず取りこぼす。** 環境変数なら黙って引き継がれる。

    旗が明示的に立っていればそれが勝つ。環境変数は既定値を下げるだけで、
    `--offline` を付けた実行を取り消すことはない。
    """
    if flag:
        return True
    return offline_from_env()


def _echo_summary(result: dict) -> None:
    """manifest の要点を標準出力に出す。コンソールはログをそのまま流す。"""
    counts = result.get("counts", {})
    typer.echo(
        f"[{result.get('phase')}] status={result.get('status')} "
        f"input={counts.get('input')} success={counts.get('success')} "
        f"failed={counts.get('failed')} skipped={counts.get('skipped')} "
        f"({result.get('duration_sec')}s)"
    )
    for w in result.get("warnings", []):
        typer.secho(f"  ⚠ {w['code']} x{w['count']}: {w.get('message') or ''}", fg="yellow")
    for out in result.get("outputs", []):
        typer.echo(f"  → {out['path']} ({out.get('records')} records)")


@app.callback(invoke_without_command=True)
def _root(
    version: Annotated[
        bool, typer.Option("--version", help="バージョンを表示して終了する")
    ] = False,
) -> None:
    if version:
        typer.echo(f"mailauth {__version__}")
        raise typer.Exit()


@app.command("p1-population")
def p1_population(
    config: Annotated[
        str, typer.Option("--config", help="母集団設定 YAML のパス")
    ] = "configs/populations/jp-prime.yaml",
    run: RunOption = "",
    limit: LimitOption = None,
    source_file: Annotated[
        Path | None,
        typer.Option(
            "--source-file",
            help="EDINETコードリストのローカルファイル。指定するとネットワークに出ない",
        ),
    ] = None,
    dry_run: DryRunOption = False,
    offline: Annotated[
        bool,
        typer.Option(
            "--offline",
            help=(
                "外部 API に問い合わせない。補完しなかったことは manifest に残る。"
                "環境変数 MAILAUTH_OFFLINE でも立つ"
            ),
        ),
    ] = False,
) -> None:
    """P1 母集団確定 ── 企業リストの取得と identity 付与。"""
    from .p1_population import PopulationNotImplementedError
    from .p1_population import run as run_p1

    run_id = validate_run_id(run or default_run_id())
    try:
        result = run_p1(
            config=config,
            run_id=run_id,
            limit=limit,
            source_file=source_file,
            dry_run=dry_run,
            offline=_offline(offline),
        )
    except PopulationNotImplementedError as exc:
        typer.secho(f"未実装: {exc}", fg="red", err=True)
        raise typer.Exit(code=2) from exc
    _echo_summary(result)
    if result.get("status") == "failed":
        raise typer.Exit(code=1)


@app.command("p2-candidates")
def p2_candidates(
    run: RunOption = "",
    limit: LimitOption = None,
    dry_run: DryRunOption = False,
    config: Annotated[
        str, typer.Option("--config", help="候補生成のパラメータ")
    ] = "configs/candidates.yaml",
) -> None:
    """P2 ドメイン候補生成 ── 企業から関連ドメイン群を展開（再現率優先）。"""
    from .p2_candidates import MissingInputError
    from .p2_candidates import run as run_p2

    run_id = validate_run_id(run or default_run_id())
    try:
        result = run_p2(run_id=run_id, limit=limit, dry_run=dry_run, config=config)
    except MissingInputError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(code=2) from exc
    _echo_summary(result)
    if result.get("status") == "failed":
        raise typer.Exit(code=1)


@app.command("ct-backfill")
def ct_backfill_cmd(
    run: RunOption = "",
    max_minutes: Annotated[
        float, typer.Option("--max-minutes", help="この実行で取りにいく時間の上限")
    ] = 45.0,
    use_crtsh: Annotated[bool, typer.Option("--crtsh/--no-crtsh", help="crt.sh を試す")] = True,
    certspotter_requests: Annotated[
        int,
        typer.Option(
            "--certspotter-requests",
            help=(
                "CertSpotter の名前1つの検索の本数の上限（Small プランは1時間に 100 本）。"
                "0 で使わない"
            ),
        ),
    ] = 100,
    certspotter_sub_requests: Annotated[
        int,
        typer.Option(
            "--certspotter-sub-requests",
            help=(
                "CertSpotter のサブドメイン込みの検索の本数の上限（Small プランは1時間に"
                " 10 本）。メール用らしいサブドメインの名前を取る。0 で使わない"
            ),
        ),
    ] = 10,
    mark_rerun: Annotated[
        str | None,
        typer.Option("--mark-rerun", help="この母集団の流し直しを頼んだと記録して終わる"),
    ] = None,
    config: Annotated[
        str, typer.Option("--config", help="候補生成のパラメータ（crt.sh の qps など）")
    ] = "configs/candidates.yaml",
    org_only: Annotated[
        bool,
        typer.Option("--org-only", help="組織名の積み残しだけを引く（月次計測の最中に使う）"),
    ] = False,
) -> None:
    """P2 の CT の積み残しを、月のあいだに少しずつ取り直す（BACKLOG 12）。

    crt.sh を qps 0.5 のまま試し、落ちていれば CertSpotter の無料枠の内側で取る。
    取れたものは同じ月のキャッシュに入り、同じ run_id の流し直しで使われる。
    """
    import os
    import time

    from .config import load_yaml
    from .ctlog import (
        CertSpotterClient,
        CrtShClient,
        backfill,
        mark_rerun_requested,
    )
    from .paths import cache_root

    run_id = validate_run_id(run or default_run_id())
    cache_dir = cache_root() / "crtsh"
    if mark_rerun:
        mark_rerun_requested(cache_dir, run_id, mark_rerun)
        typer.echo(f"{run_id} / {mark_rerun}: 流し直しを頼んだと記録した")
        return
    if offline_from_env():
        typer.echo("MAILAUTH_OFFLINE のため取りにいかない")
        return

    ct_cfg = load_yaml(config).get("ct", {})
    crtsh = (
        CrtShClient(
            cache_dir=cache_dir,
            month=run_id,
            qps=float(ct_cfg.get("qps", 0.5)),
            timeout=float(ct_cfg.get("timeout_sec", 60)),
            retries=int(ct_cfg.get("retries", 2)),
            # **P2 より絞る**（candidates.yaml の backfill_concurrency に理由）
            concurrency=int(ct_cfg.get("backfill_concurrency", 4)),
            # **補充では早めに見切る。** 落ちている相手を何十本も叩かない
            down_after=5,
        )
        if use_crtsh
        else None
    )
    # **鍵なしでは使わない。** SSLMate の資料は、鍵なしの問い合わせを「個人利用か
    # 評価目的」に限り、本番ではアカウント登録を求めている（2026-11-02 に確認、
    # sslmate.com/help/reference/ct_search_api_v1）。毎月の定期処理は本番である。
    # 無料の Small プラン（$0）の鍵を MAILAUTH_CERTSPOTTER_API_KEY に置けば使う
    certspotter_key = os.environ.get("MAILAUTH_CERTSPOTTER_API_KEY") or None
    certspotter = (
        CertSpotterClient(
            cache_dir=cache_dir,
            month=run_id,
            api_key=certspotter_key,
            max_requests=certspotter_requests,
            # 起点ドメインの補充は名前1つの検索（100 本/時の枠）で足りる
            include_subdomains=False,
        )
        if certspotter_requests > 0 and certspotter_key
        else None
    )
    # サブドメインの名前はもう1つの枠（サブドメイン込みの検索、10 本/時）で取る
    certspotter_sub = (
        CertSpotterClient(
            cache_dir=cache_dir,
            month=run_id,
            api_key=certspotter_key,
            max_requests=certspotter_sub_requests,
        )
        if certspotter_sub_requests > 0 and certspotter_key
        else None
    )
    if certspotter_requests > 0 and not certspotter_key:
        typer.secho(
            "MAILAUTH_CERTSPOTTER_API_KEY が無いので CertSpotter は使わない"
            "（鍵なしは個人利用・評価目的に限られている）",
            fg="yellow",
            err=True,
        )
    report = backfill(
        cache_dir,
        run_id,
        crtsh=crtsh,
        certspotter=None if org_only else certspotter,
        deadline=time.monotonic() + max_minutes * 60,
        org_only=org_only,
        certspotter_sub=certspotter_sub,
    )
    typer.echo(json.dumps(report.to_dict(), ensure_ascii=False, indent=1))


@app.command("ct-mail-queue")
def ct_mail_queue_cmd(
    entities: Annotated[str, typer.Option("--entities", help="P1 の entities.parquet（silver）")],
    run: RunOption = "",
) -> None:
    """CertSpotter でサブドメインの名前を取る順番を、silver の企業一覧から書く。

    次の月からは P2 が書く。**その月の P2 が済んだあと**に順番を作るためのもの
    （日経225 の会社の公式サイトを前に置く）。
    """
    import pandas as pd

    from .ctlog import write_mail_queue
    from .normalize import normalize_securities_code
    from .p1_population.index_members import load_derived
    from .paths import cache_root

    run_id = validate_run_id(run or default_run_id())
    df = pd.read_parquet(entities)
    pops = {str(p) for v in df.get("population_ids", []) for p in (v if v is not None else [])}
    population = sorted(pops)[0] if len(pops) == 1 else "mixed"
    first: set[str] = set()
    for d in load_derived():
        if d.parent == population and d.match == "securities_code":
            first |= d.codes()
    ranked = []
    for n, (_, row) in enumerate(df.iterrows()):
        dom = row.get("official_domain")
        if not isinstance(dom, str) or not dom or row.get("status") == "delisted":
            continue
        sec = row.get("securities_code")
        code = normalize_securities_code(sec if isinstance(sec, str) else None)
        ranked.append((0 if code in first else 1, n, dom))
    path = write_mail_queue(cache_root() / "crtsh", run_id, population,
                            [d for _, _, d in sorted(ranked)])
    typer.echo(json.dumps({"population": population, "domains": len(ranked),
                           "first": sum(1 for r in ranked if r[0] == 0), "path": str(path)},
                          ensure_ascii=False))


@app.command("drs-discover")
def drs_discover_cmd(
    entities: Annotated[str, typer.Option("--entities", help="P1 の entities.parquet（silver）")],
    population: Annotated[str, typer.Option("--population", help="母集団（出力の名前に使う）")],
    out: Annotated[str, typer.Option("--out", help="暗号化した結果を書く場所")],
    facts: Annotated[
        str, typer.Option("--facts", help="P5 の facts.parquet（すでに測ったドメインを除く）")
    ] = "",
    run: RunOption = "",
    max_minutes: Annotated[
        float, typer.Option("--max-minutes", help="DRS を引く時間の上限（DNS は別）")
    ] = 240.0,
    limit: Annotated[int, typer.Option("--limit", help="先頭の N 社だけ（試すとき）")] = 0,
    max_new: Annotated[
        int, typer.Option("--max-new-per-company", help="1社で測る新しいドメインの上限")
    ] = 300,
) -> None:
    """DRS（WhoisXML の Reverse WHOIS）で、まだ測っていないドメインを探して測る。

    **結果は暗号化してしか書かない**（WhoisXML の規約：社内利用のみ。このリポジトリと
    ログは公開）。標準出力に出すのは、回数・クレジット・誤りの種類だけ。
    `MAILAUTH_WHOISXML_API_KEY` が無ければ、理由を書いて何もせず終わる。
    """
    import os
    import time

    import pandas as pd

    from .config import load_yaml
    from .drs_discover import run as drs_run
    from .drs_discover import write_outputs
    from .exclusions import load as load_exclusions
    from .exclusions import require_available
    from .paths import cache_root, config_path
    from .resolver import DnsResolver
    from .sealed import KEY_ENV, derive_key
    from .whoisxml import ReverseWhoisClient

    run_id = validate_run_id(run or default_run_id())
    api_key = os.environ.get(KEY_ENV, "").strip()
    if not api_key:
        typer.echo(json.dumps({"skipped": f"{KEY_ENV} が設定されていない"}, ensure_ascii=False))
        return
    key = derive_key(api_key)
    excluded = load_exclusions()
    require_available(excluded)

    ent = pd.read_parquet(entities)
    fct = pd.read_parquet(facts, columns=["domain_id"]) if facts else None
    cand = config_path("candidates.yaml")
    cfg = load_yaml(cand) if cand.is_file() else {}
    res_cfg = (cfg or {}).get("resolver") or {}
    resolver = DnsResolver(
        nameservers=res_cfg.get("nameservers") or None,
        timeout=float(res_cfg.get("timeout_sec", 5)),
        retries=int(res_cfg.get("retries", 2)),
        qps=float(res_cfg.get("qps", 20)),
    )
    client = ReverseWhoisClient(
        api_key,
        cache_dir=cache_root() / "whoisxml" / f"month={run_id}" / population,
        cache_key=key,
    )
    try:
        results, rows, summary = drs_run(
            ent,
            fct,
            population=population,
            month=run_id,
            lookup=client.lookup,
            resolver=resolver,
            excluded=excluded,
            max_new_per_entity=max_new,
            deadline=time.monotonic() + max_minutes * 60,
            limit=limit or None,
            client_stats=lambda: {
                "previews": client.previews,
                "purchases": client.purchases,
                "errors_by_kind": client.errors_by_kind,
                "stopped": client.stopped,
            },
        )
    finally:
        client.close()
    write_outputs(Path(out), results, rows, summary, key)
    # **件数の要約だけ。** 見つかった数も出さない（取得データの派生物になる）
    typer.echo(json.dumps(
        {
            "population": summary.population,
            "month": summary.month,
            "entities_total": summary.entities_total,
            "entities_searched": summary.entities_searched,
            "excluded_entities": summary.excluded_entities,
            "previews": summary.previews,
            "purchases_credits": summary.purchases,
            "from_cache": summary.lookups_from_cache,
            "errors_by_kind": summary.errors_by_kind,
            "stopped": summary.stopped,
            "out_of_time": summary.out_of_time,
            "elapsed_sec": summary.elapsed_sec,
        },
        ensure_ascii=False,
        indent=1,
    ))
    if summary.stopped:
        raise typer.Exit(code=2)


@app.command("drs-unseal")
def drs_unseal_cmd(
    src: Annotated[str, typer.Argument(help="暗号化したファイル")],
    dest: Annotated[str, typer.Argument(help="書き出す先")],
) -> None:
    """暗号化した DRS の結果を戻す（デプロイで、認証の内側に置くとき）。

    **中身を標準出力に出さない。** ファイルに書くだけ。
    """
    import os

    from .sealed import KEY_ENV, derive_key, read_sealed

    api_key = os.environ.get(KEY_ENV, "").strip()
    if not api_key:
        typer.echo(f"{KEY_ENV} が設定されていない", err=True)
        raise typer.Exit(code=1)
    data = read_sealed(Path(src), derive_key(api_key))
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    Path(dest).write_bytes(data)


@app.command("watchdog")
def watchdog_cmd(
    runs: Annotated[str, typer.Option("--runs", help="ワークフローの実行一覧（JSON の配列）")],
    month: Annotated[str, typer.Option("--month", help="見る月（YYYY-MM）")] = "",
    only: Annotated[
        str, typer.Option("--only", help="このワークフローを頼むものだけ出す（例 watchdog.yml）")
    ] = "",
) -> None:
    """起動漏れの見張り役。頼むべき起動を1行ずつ JSON で出す（頼むのはワークフロー）。"""
    import datetime as dt

    import pandas as pd

    from .paths import config_path, gold_root
    from .watchdog import decide, parse_runs

    month = month or dt.datetime.now(dt.UTC).strftime("%Y-%m")
    rows = json.loads(Path(runs).read_text(encoding="utf-8"))
    gold = gold_root() / f"month={month}" / "stats_overall.parquet"
    pops: set[str] = set()
    if gold.is_file():
        pops = {str(p) for p in pd.read_parquet(gold, columns=["population_id"])["population_id"]}
    group_csv = config_path("configs/domains/subsidiary_domains.csv")
    has_group = group_csv.is_file() and ",found," in group_csv.read_text(encoding="utf-8")
    for action in decide(dt.datetime.now(dt.UTC), parse_runs(rows), month=month,
                         gold_populations=pops, has_group_list=has_group):
        if only and action.workflow != only:
            continue
        typer.echo(json.dumps(action.to_dict(), ensure_ascii=False))


@app.command("p3-domains")
def p3_domains(
    run: RunOption = "",
    limit: LimitOption = None,
    dry_run: DryRunOption = False,
    config: Annotated[
        str, typer.Option("--config", help="確度判定のパラメータ")
    ] = "configs/candidates.yaml",
) -> None:
    """P3 メールドメイン確定 ── 候補を絞り三段の確度フラグを付ける。"""
    from .p3_domains import MissingInputError
    from .p3_domains import run as run_p3

    run_id = validate_run_id(run or default_run_id())
    try:
        result = run_p3(run_id=run_id, limit=limit, dry_run=dry_run, config=config)
    except MissingInputError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(code=2) from exc
    _echo_summary(result)
    if result.get("status") == "failed":
        raise typer.Exit(code=1)


@app.command("p4-measure")
def p4_measure(
    run: RunOption = "",
    method: Annotated[
        str, typer.Option("--method", help="計測バックエンド。dnspython | zdns")
    ] = "dnspython",
    tier: Annotated[
        str | None, typer.Option("--tier", help="階層を絞る。A（フル）| C（簡易）")
    ] = None,
    limit: LimitOption = None,
    dry_run: DryRunOption = False,
    resume: Annotated[
        bool,
        typer.Option(
            "--resume",
            help=(
                "同じ run の続きから測る。時間切れで殺された実行が残した bronze を読み、"
                "最後まで書けたドメインを飛ばす"
            ),
        ),
    ] = False,
    max_minutes: Annotated[
        float | None,
        typer.Option(
            "--max-minutes",
            help=(
                "持ち時間（分）。過ぎたら新しいドメインに手を付けずに止まり、manifest を書く。"
                "続きは --resume で測る"
            ),
        ),
    ] = None,
) -> None:
    """P4 DNS計測 ── メール認証レコードを取得し bronze に生保存。"""
    from .p4_measure import MissingInputError, UnknownBackendError
    from .p4_measure import run as run_p4

    run_id = validate_run_id(run or default_run_id())
    try:
        result = run_p4(
            run_id=run_id,
            method=method,
            tier=tier,
            limit=limit,
            dry_run=dry_run,
            resume=resume,
            max_minutes=max_minutes,
        )
    except (MissingInputError, UnknownBackendError) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(code=2) from exc
    _echo_summary(result)
    if result.get("status") == "failed":
        raise typer.Exit(code=1)


@app.command("p4-compare")
def p4_compare(
    run: RunOption = "",
    methods: Annotated[
        str | None,
        typer.Option("--methods", help="比べる手法。既定は bronze にある全部"),
    ] = None,
    resolvers: Annotated[
        str | None,
        typer.Option(
            "--resolvers",
            help="リゾルバ間のクロスチェック。指定すると抽出分だけ DNS に出る",
        ),
    ] = None,
    sample: Annotated[
        float | None,
        typer.Option("--sample", help="クロスチェックの抽出率。既定は measure.yaml"),
    ] = None,
    limit: LimitOption = None,
    dry_run: DryRunOption = False,
) -> None:
    """P4 手法比較 ── 複数手法・複数リゾルバの観測差分を出す。"""
    from .p4_measure import MissingInputError, UnknownBackendError
    from .p4_measure.compare_runner import run as run_compare

    run_id = validate_run_id(run or default_run_id())
    try:
        result = run_compare(
            run_id=run_id,
            methods=[m.strip() for m in methods.split(",")] if methods else None,
            resolvers=[r.strip() for r in resolvers.split(",")] if resolvers else None,
            sample_rate=sample,
            limit=limit,
            dry_run=dry_run,
        )
    except (MissingInputError, UnknownBackendError) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(code=2) from exc
    _echo_summary(result)
    if result.get("status") == "failed":
        raise typer.Exit(code=1)


@app.command("p5-parse")
def p5_parse(
    run: RunOption = "",
    limit: LimitOption = None,
    dry_run: DryRunOption = False,
    no_dns: Annotated[
        bool,
        typer.Option(
            "--no-dns",
            help="Tree Walk・rua 宛先検証・MTA-STS ポリシー取得をしない（外に出ない）",
        ),
    ] = False,
) -> None:
    """P5 パース ── bronze を構造化し仕様に照らして解釈する。"""
    from .config import load_measure_config
    from .p5_parse import MissingInputError
    from .p5_parse import run as run_p5
    from .resolver import DnsResolver

    run_id = validate_run_id(run or default_run_id())
    resolver = None
    measure_cfg = load_measure_config()
    rate = measure_cfg.get("rate", {})
    policy_fetcher = None
    if not no_dns:
        resolver = DnsResolver(
            timeout=float(rate.get("timeout_sec", 5)),
            retries=int(rate.get("retries", 3)),
            qps=float(rate.get("qps", 20)),
        )
        if (measure_cfg.get("extras") or {}).get("https_fetch", False):
            from .config import credential
            from .p5_parse.mta_sts_policy import live_fetcher

            # **連絡先を名乗る。** 相手の運用者がアクセスの主を確かめられるように
            contact = credential("MAILAUTH_CONTACT_EMAIL")
            ua = "mailauth-observatory/0.1" + (f" ({contact})" if contact else "")
            policy_fetcher = live_fetcher(ua)
    try:
        result = run_p5(
            run_id=run_id,
            limit=limit,
            dry_run=dry_run,
            resolver=resolver,
            # P4 と同じつまみ。投げる間隔（qps）は resolver が全スレッドで守る
            concurrency=int(rate.get("concurrency", 1)),
            policy_fetcher=policy_fetcher,
        )
    except MissingInputError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(code=2) from exc
    _echo_summary(result)
    if result.get("status") == "failed":
        raise typer.Exit(code=1)


@app.command("p6-infer")
def p6_infer(
    run: RunOption = "",
    limit: LimitOption = None,
    dry_run: DryRunOption = False,
) -> None:
    """P6 推察 ── fact からメール基盤とセキュリティ製品を推定する。"""
    from .p6_infer import MissingInputError
    from .p6_infer import run as run_p6
    from .p6_infer.fingerprints import FingerprintError

    run_id = validate_run_id(run or default_run_id())
    try:
        result = run_p6(run_id=run_id, limit=limit, dry_run=dry_run)
    except (MissingInputError, FingerprintError) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(code=2) from exc
    _echo_summary(result)
    if result.get("status") == "failed":
        raise typer.Exit(code=1)


@app.command("p7-aggregate")
def p7_aggregate(
    run: RunOption = "",
    dry_run: DryRunOption = False,
    min_cell_size: Annotated[
        int | None,
        typer.Option(
            "--min-cell-size",
            help="業種別集計のセル秘匿の閾値。既定は5（k-匿名性の実務値）",
        ),
    ] = None,
) -> None:
    """P7 集計 ── 公開用の統計を gold に生成し前月差分を計算する。"""
    from .p7_aggregate import DegradedRunError, MissingInputError, TruncatedRunError
    from .p7_aggregate import run as run_p7

    run_id = validate_run_id(run or default_run_id())
    try:
        result = run_p7(run_id=run_id, dry_run=dry_run, threshold=min_cell_size)
    except (DegradedRunError, MissingInputError, TruncatedRunError) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(code=2) from exc
    _echo_summary(result)
    if result.get("status") == "failed":
        raise typer.Exit(code=1)


@app.command("p8-publish")
def p8_publish(
    run: RunOption = "",
    dry_run: DryRunOption = False,
    config: Annotated[str, typer.Option("--config", help="公開の設定")] = "configs/publish.yaml",
    any_month: Annotated[
        bool,
        typer.Option(
            "--any-month",
            help="gold にある月をそのまま出す。指定月が無くてもエラーにしない（CI 用）",
        ),
    ] = False,
) -> None:
    """P8 公開 ── gold を公開サイトのデータに書き出し表現規約を検査する。"""
    from .p8_publish import MissingInputError, PublishBlockedError
    from .p8_publish import run as run_p8

    run_id = validate_run_id(run or default_run_id())
    try:
        result = run_p8(run_id=run_id, dry_run=dry_run, config=config, require_month=not any_month)
    except MissingInputError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(code=2) from exc
    except PublishBlockedError as exc:
        # 公開してはいけないものが混ざっている。警告では済ませない
        typer.secho(f"公開を中止しました: {exc}", fg="red", err=True)
        raise typer.Exit(code=3) from exc
    _echo_summary(result)
    if result.get("status") == "failed":
        raise typer.Exit(code=1)


def _stub_command(phase: str):
    def command(run: RunOption = "") -> None:
        run_id = validate_run_id(run or default_run_id())
        try:
            not_implemented(phase, run_id)
        except PhaseNotImplementedError as exc:
            typer.secho(str(exc), fg="red", err=True)
            raise typer.Exit(code=2) from exc

    command.__name__ = phase
    return command


#: 実装済みのフェーズ。残りはスタブとして登録する
IMPLEMENTED = {
    "p1_population",
    "p2_candidates",
    "p3_domains",
    "p4_measure",
    "p5_parse",
    "p6_infer",
    "p7_aggregate",
    "p8_publish",
}

for _phase in PHASES:
    if _phase in IMPLEMENTED:
        continue
    # p4_measure -> p4-measure
    _cmd_name = _phase.replace("_", "-", 1).replace("_", "-")
    app.command(_cmd_name, help=f"{_phase.upper()} {PHASE_LABELS[_phase]} ── 未実装")(
        _stub_command(_phase)
    )


@app.command("run-report")
def run_report(
    run: RunOption = "",
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Markdown の書き出し先。省略すると標準出力"),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="JSON で出す")] = False,
    fail_on_error: Annotated[
        bool,
        typer.Option(
            "--fail-on-error",
            help="失敗した工程があれば終了コード1。未実行は失敗にしない",
        ),
    ] = False,
) -> None:
    """八工程の manifest を1つにまとめる（月次実行の記録）。"""
    from .report import NOT_RUN, collect, exists, to_markdown

    run_id = validate_run_id(run or default_run_id())
    if not exists(run_id):
        typer.secho(f"run {run_id} がありません", fg="red", err=True)
        raise typer.Exit(code=2)

    report = collect(run_id)
    if as_json:
        typer.echo(json.dumps(report.to_dict(), ensure_ascii=False, indent=1))
    else:
        text = to_markdown(report)
        if out is None:
            typer.echo(text)
        else:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            typer.echo(f"→ {out}")

    if report.status == NOT_RUN:
        typer.secho("どの工程も実行されていません", fg="yellow", err=True)
    for phase in report.failed_phases:
        typer.secho(f"  ✗ {phase.phase}: {phase.error or '理由の記録なし'}", fg="red")

    if fail_on_error and report.failed_phases:
        raise typer.Exit(code=1)


#: 英語ページの前書き。**フッタの限界の明示は言語ごとに要る**
#: （設定ファイルのフッタは日本語なので、英語ページは自分で持つ）。
_EN_FRONT_MATTER = (
    "---\n"
    "title: Change log\n"
    "footer: This site measures conformance to published standards and is not "
    'an overall security assessment. Data is <a href="/en/terms">CC0</a>.\n'
    "---\n\n"
)


@app.command("changelog")
def changelog_cmd(
    out: Annotated[
        Path | None,
        typer.Option("--out", help="書き出し先。既定は site/src/changelog.md"),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="JSON で出す")] = False,
    stdout: Annotated[bool, typer.Option("--stdout", help="ファイルに書かず標準出力へ")] = False,
) -> None:
    """変更履歴を gold と manifest から生成する。

    版が上がったことは機械が検出するが、**それが数字にどう影響したかは
    人が書く。** 生成物には解釈の欄が空いたまま出る。
    """
    from .changelog import available_months, build, to_json, to_markdown
    from .paths import config_path

    months = available_months()
    if not months:
        typer.secho(
            "gold がまだありません。先に p7-aggregate を実行してください",
            fg="yellow",
            err=True,
        )
    entries = build(months)

    if as_json:
        typer.echo(to_json(entries))
        return

    if stdout:
        typer.echo(to_markdown(entries))
        return

    target = out or config_path("site/src/changelog.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(to_markdown(entries), encoding="utf-8")
    typer.echo(f"→ {target}（{len(entries)} か月分）")

    # **英語版も同時に出す。** 変更履歴が片方の言語にしか無いと、
    # もう片方で読んだ人は「数字が動いた理由」を確かめる場所を持たない。
    # `--out` を指定した場合は書かない（出力先が1つ指定されているため）
    if out is None:
        en_target = config_path("site/src/en/changelog.md")
        en_target.parent.mkdir(parents=True, exist_ok=True)
        en_target.write_text(_EN_FRONT_MATTER + to_markdown(entries, lang="en"), encoding="utf-8")
        typer.echo(f"→ {en_target}")

    pending = [e.month for e in entries if e.has_measurement_change]
    if pending:
        typer.secho(
            f"  ⚠ 計測側の変更があった月: {', '.join(pending)}。「解釈」の欄を人が埋めること",
            fg="yellow",
        )


@app.command("worklist")
def worklist_cmd(
    run: RunOption = "",
    out: Annotated[
        Path | None,
        typer.Option("--out", help="書き出し先。既定は runs/<run_id>-worklist.md"),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="JSON で出す")] = False,
    stdout: Annotated[bool, typer.Option("--stdout", help="ファイルに書かず標準出力へ")] = False,
) -> None:
    """未知 MX ホストの月次作業リストを作る。

    P6 は未知ホストを頻度順で manifest に出しているが、**一覧が出るだけでは
    routine にならない。** 毎月同じ顔ぶれが並んでいても気付けない。

    ここでは月をまたいで「何か月連続で未知のままか」を数え、調査して同定
    できなかったホストを未着手と区別する。
    """
    import json as _json

    from . import worklist as mod
    from .paths import repo_root

    run_id = validate_run_id(run or default_run_id())
    result = mod.build(run_id)

    if as_json:
        typer.echo(_json.dumps(result.to_dict(), ensure_ascii=False, indent=1))
        return

    text = mod.to_markdown(result)
    if stdout:
        typer.echo(text)
    else:
        target = out or repo_root() / "runs" / f"{run_id}-worklist.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        typer.echo(
            f"→ {target}（手を付けるもの {len(result.hosts)} 件 / "
            f"調査済み {len(result.set_aside)} 件）"
        )

    if result.stale:
        typer.secho(
            f"  ⚠ {mod.STALE_MONTHS} か月以上そのままのホストが "
            f"{len(result.stale)} 件: " + ", ".join(h.registered_domain for h in result.stale[:5]),
            fg="yellow",
        )
    if result.truncated:
        typer.secho(
            f"  ⚠ P6 の未知ホスト一覧が上限 {mod.TOP_N} 件に達している。"
            "一覧に無いホストが残っている",
            fg="yellow",
        )
    if not result.unidentified_available:
        typer.secho(
            "  ⚠ 調査済みの記録を読めていないため、すべて未着手として並べた",
            fg="yellow",
        )


@app.command("corrections")
def corrections_cmd(
    out: Annotated[
        Path | None,
        typer.Option("--out", help="書き出し先。既定は runs/corrections-log.md"),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="JSON で出す")] = False,
    stdout: Annotated[bool, typer.Option("--stdout", help="ファイルに書かず標準出力へ")] = False,
    fail_on_overdue: Annotated[
        bool,
        typer.Option(
            "--fail-on-overdue",
            help="審査の上限を超えた申告があれば exit code 1 で終わる",
        ),
    ] = False,
) -> None:
    """訂正申告の登録簿から訂正履歴を書き出す。

    **公開サイトには出さない。** 本システムは内部運用で、外部からの訂正申告を
    受け付けていない。登録簿と審査期限の仕組みは残してある ── 第2層（個社名
    付き明細）を外部に出す段になれば、訂正窓口の常設は名誉毀損の抗弁における
    公益目的の立証材料になるため（DESIGN.md 1.4）。そのとき公開先を戻す。

    **審査中のものも、訂正しなかったものも載せる。** 訂正した分だけを載せると、
    申告が何件あってどう扱われたのかが読み手に分からない。

    審査は受付から48時間以内を目標、72時間を上限とする（DESIGN.md Sprint 10）。
    超過を機械的に検出する。**書いただけでは守られない。**
    """
    from . import corrections as mod
    from .paths import config_path

    registry = mod.load()

    if as_json:
        typer.echo(mod.to_json(registry))
        return

    text = mod.to_markdown(registry)
    if stdout:
        typer.echo(text)
    else:
        target = out or config_path("runs/corrections-log.md")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        typer.echo(f"→ {target}（{len(registry.entries)} 件）")

    if not registry.available:
        # **「読めなかった」を「申告0件」として通さない**
        typer.secho("  ⚠ 登録簿を読めていない。**「申告0件」ではない**", fg="red", err=True)
        for problem in registry.problems + registry.notes:
            typer.secho(f"    - {problem}", fg="red", err=True)
        raise typer.Exit(code=2)

    open_entries = registry.open_entries()
    if open_entries:
        typer.echo(f"  審査中/受付: {', '.join(e.id for e in open_entries)}")
    overdue = registry.overdue()
    if overdue:
        typer.secho(
            f"  ⚠ 審査の上限（{mod.SLA_LIMIT_HOURS} 時間）を超過: "
            f"{', '.join(e.id for e in overdue)}",
            fg="red",
        )
        if fail_on_overdue:
            raise typer.Exit(code=1)


@app.command("notify-plan")
def notify_plan_cmd(
    run: RunOption = "",
    config: Annotated[
        str, typer.Option("--config", help="通知の設定（publish.yaml の notify 節）")
    ] = "configs/publish.yaml",
    limit: Annotated[int | None, typer.Option("--limit", help="先頭 N 件だけを計画にする")] = None,
    only: Annotated[str, typer.Option("--only", help="対象ドメインをカンマ区切りで絞る")] = "",
    no_https: Annotated[
        bool,
        typer.Option(
            "--no-https",
            help="security.txt を取りに HTTPS を叩かない（「見ていない」と記録する）",
        ),
    ] = False,
    stdout: Annotated[bool, typer.Option("--stdout", help="ファイルに書かず標準出力へ")] = False,
) -> None:
    """事前通知の計画を作る。**メールは送らない。**

    送信の可否は運用上の判断であり、コードが勝手に始めてよいものではない。
    このコマンドが作るのは「誰にどの文面を送るか」の一覧までである。

    作る前に4つの門を通る。どれも警告ではなく停止である。
    送信元自身の認証が完全準拠か / オプトアウト登録簿が読めているか /
    訂正窓口があるか / 文面が語彙規約と営業要素の検査を通るか。
    """
    from .p9_notify import MissingInputError, PlanBlockedError, SelfComplianceError
    from .p9_notify import run as run_p9

    run_id = validate_run_id(run or default_run_id())
    domains = [d.strip() for d in only.split(",") if d.strip()]
    try:
        plan, written = run_p9(
            run_id,
            config=config,
            limit=limit,
            only=domains or None,
            fetch_https=False if no_https else None,
            write=not stdout,
        )
    except MissingInputError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(code=2) from exc
    except SelfComplianceError as exc:
        # **自分の設定が不備な状態では通知を作らない**
        typer.secho(f"通知計画を作りませんでした:\n{exc}", fg="red", err=True)
        raise typer.Exit(code=3) from exc
    except PlanBlockedError as exc:
        typer.secho(f"通知計画を作りませんでした: {exc}", fg="red", err=True)
        raise typer.Exit(code=3) from exc

    if stdout:
        typer.echo(plan.to_markdown())
        return

    typer.echo(
        f"[notify-plan] 対象 {plan.count} 件 / 対象外 {len(plan.skipped)} 件 "
        f"（毎秒{plan.rate_per_sec:g}通で約{plan.duration_sec / 60:.0f}分）"
    )
    for path in written.get("paths", []):
        typer.echo(f"  → {path}")
    typer.secho(
        "  ⚠ このコマンドは送信していません。"
        f"第2層を出せる最短日は {plan.earliest_publish.isoformat()} です",
        fg="yellow",
    )


@app.command("offload")
def offload_cmd(
    run: RunOption = "",
    dry_run: DryRunOption = False,
) -> None:
    """bronze / silver を R2 に退避する（Git には入れない層）。"""
    from .offload import OffloadError, offload

    run_id = validate_run_id(run or default_run_id())
    try:
        plan, result = offload(run_id, dry_run=dry_run)
    except OffloadError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(code=2) from exc

    typer.echo(
        f"[offload] 対象 {plan.count} 件 / {plan.total_bytes} バイト → "
        f"送信 {result.uploaded} 件 失敗 {result.failed} 件"
    )
    # **宛先ごとに分けて出す。** 片方だけ失敗したときにどちらを再実行すれば
    # よいか分からないと、再実行が全宛先へのやり直しになる
    for name, sent in sorted(result.by_destination.items()):
        typer.echo(
            f"  {name}: 送信 {sent.uploaded} 件 失敗 {sent.failed} 件"
            + (f"（{sent.reason}）" if sent.reason else "")
        )
    if result.reason:
        typer.secho(f"  ⚠ {result.reason}", fg="yellow")
    for note in result.notes:
        # 持続性の基準を満たしていないことは、送信が成功していても言う
        typer.secho(f"  ⚠ {note}", fg="yellow")
    for error in result.errors:
        typer.secho(f"  ✗ {error}", fg="red", err=True)
    if result.failed:
        raise typer.Exit(code=1)


@app.command("status")
def status(
    run: RunOption = "",
    as_json: Annotated[bool, typer.Option("--json", help="JSON で出力する")] = False,
) -> None:
    """指定 run の各フェーズの manifest を要約する。"""
    from .manifest import read_manifest

    run_id = validate_run_id(run or default_run_id())
    rows = []
    for phase in PHASES:
        m = read_manifest(phase_dir(run_id, phase))
        rows.append(
            {
                "phase": phase,
                "label": PHASE_LABELS[phase],
                "status": (m or {}).get("status", "not_run"),
                "counts": (m or {}).get("counts", {}),
                "duration_sec": (m or {}).get("duration_sec"),
            }
        )

    if as_json:
        typer.echo(json.dumps({"run_id": run_id, "phases": rows}, ensure_ascii=False, indent=2))
        return

    typer.echo(f"run {run_id}")
    for r in rows:
        c = r["counts"]
        counts = (
            f"in={c.get('input', '-')} ok={c.get('success', '-')} "
            f"ng={c.get('failed', '-')} skip={c.get('skipped', '-')}"
            if c
            else ""
        )
        typer.echo(f"  {r['phase']:<16} {r['status']:<10} {counts}")


@app.command("view")
def view(
    run: RunOption = "",
    view_id: Annotated[
        str, typer.Option("--view", help="ビューID。configs/views/ の定義")
    ] = "jp-all",
    by: Annotated[
        str | None,
        typer.Option("--by", help="集計軸。common12 | industry | segment | country | status"),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="JSON で出力する")] = False,
) -> None:
    """計測済みの run を別の軸で見る。

    計測は全上場で一度だけ回し、見るときに絞る。

        mailauth view --run 2026-08 --view jp-all   --by common12
        mailauth view --run 2026-08 --view jp-prime --by common12
        mailauth view --run 2026-08 --view jp-all   --by segment
    """
    from .io import read_parquet
    from .paths import phase_output
    from .views import get_view, summarize

    run_id = validate_run_id(run or default_run_id())
    df = read_parquet(phase_output(run_id, "p1_population", "entities.parquet"))
    if df is None:
        typer.secho(
            f"run {run_id} の entities.parquet がありません。先に p1-population を実行してください",
            fg="red",
            err=True,
        )
        raise typer.Exit(code=1)

    try:
        cfg = get_view(view_id)
    except KeyError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(code=2) from exc

    result = summarize(df, cfg, group_by=by)

    if as_json:
        typer.echo(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return

    typer.echo(f"{result.label}（{result.view_id}） run={run_id} 軸={result.group_by}")
    for w in result.warnings:
        typer.secho(f"  ⚠ {w}", fg="yellow")
    if not result.groups:
        typer.echo("  該当なし")
    for g in result.groups:
        bar = "▓" * max(1, round(g["share"] * 40)) if g["n"] else ""
        typer.echo(f"  {g['label']:<20} {g['n']:>6}  {g['share']:>6.1%} {bar}")
    typer.echo(f"  {'合計':<20} {result.total:>6}")
    cov = result.coverage
    typer.echo(
        f"  （run全体 {cov['entities_in_run']} 社 / うち本ビュー {cov['entities_in_view']} 社"
        f" / 区分付き {cov['with_segment']} 社）"
    )


@app.command("views")
def views() -> None:
    """使えるビューの一覧。"""
    from .views import list_views

    for cfg in list_views():
        need = "（要 市場区分データ）" if cfg.requires_segment else ""
        typer.echo(f"{cfg.id:<14} {cfg.label}{need}")


@app.command("runs")
def runs() -> None:
    """存在する run の一覧。"""
    ids = list_run_ids()
    if not ids:
        typer.echo("run がまだありません")
        return
    for run_id in ids:
        typer.echo(run_id)


@app.command("populations")
def populations() -> None:
    """母集団プリセットの一覧と実装状況。"""
    for cfg in list_populations():
        state = "実装済" if cfg.implemented and cfg.enabled else "未実装/無効"
        note = f" ({cfg.blocked_by})" if cfg.blocked_by else ""
        typer.echo(f"{cfg.id:<16} {cfg.country:<6} {state:<12} {cfg.label}{note}")


@app.command("access-check")
def access_check_cmd(
    as_json: Annotated[bool, typer.Option("--json", help="機械可読で出す")] = False,
) -> None:
    """アクセス制御が**実際に**掛かっているかを外から確かめる。

    `configs/publish.yaml` の `access.protected_paths` を認証なしで叩き、
    弾かれることを確認する。設定ファイルの申告は証拠にならないので、
    第2層を出す実行では P8 がこれと同じ検査を必ず通す。
    """
    from . import access as access_mod

    cfg = access_mod.load()
    report = access_mod.verify(cfg)

    if as_json:
        typer.echo(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        raise typer.Exit(0 if report.verified else 1)

    if cfg.idp:
        typer.echo(f"ID プロバイダ: {cfg.idp}")
    if cfg.allowed_email_domains:
        typer.echo("通すメールドメイン: " + ", ".join(cfg.allowed_email_domains))
        typer.echo(
            "  ※ この値は記録であって検査には使えない。"
            "Cloudflare Access 側にメールドメインの条件を置くこと"
        )
    typer.echo("")

    for p in report.probes:
        mark = {"protected": "○", "open": "×", "unknown": "?"}.get(p.state, "?")
        typer.secho(
            f"  {mark} {p.url}  {p.detail}",
            fg={"protected": "green", "open": "red"}.get(p.state, "yellow"),
        )
    if not report.probes:
        typer.echo("  （検査できなかった）")
    typer.echo("")

    if report.verified:
        typer.secho("すべての対象パスが認証に弾かれた", fg="green")
        tier2_path = (access_mod.load_yaml("configs/publish.yaml").get("deploy") or {}).get(
            "tier2_path"
        )
        if access_mod.tier1_is_gated(report, tier2_path):
            typer.secho(
                "⚠ 第1層まで認証の内側にある。試験中なら妥当だが、公開前に外すこと",
                fg="yellow",
            )
        raise typer.Exit(0)

    for reason in report.reasons():
        typer.secho(f"  ✗ {reason}", fg="red", err=True)
    raise typer.Exit(1)


@app.command("noindex-check")
def noindex_check_cmd(
    paths: Annotated[
        str,
        typer.Option("--paths", help="確かめるパス。カンマ区切り"),
    ] = "/,/data/stats_overall.json",
) -> None:
    """検索エンジンに載らない設定が**実際に配信されているか**を確かめる。

    設定ファイルに書いたことと、配信されているものは別である。
    `X-Robots-Tag` を優先して見る ── meta robots は HTML にしか効かず、
    公開データ（JSON / CSV）を直接リンクされた場合に届かない。
    """
    from . import access as access_mod

    cfg = access_mod.load()
    if not cfg.verify_base_url:
        typer.secho(
            "公開サイトの URL が未設定。環境変数 MAILAUTH_SITE_BASE_URL に入れること"
            "（configs/publish.yaml の access.verify_base_url でも読むが、"
            "**リポジトリを public にするなら住所を書き残さない方がよい**）",
            fg="red",
            err=True,
        )
        raise typer.Exit(2)

    base = cfg.verify_base_url.rstrip("/")
    results = []
    for path in [p.strip() for p in paths.split(",") if p.strip()]:
        r = access_mod.probe_noindex(base + "/" + path.lstrip("/"))
        results.append(r)
        mark = {"protected": "○", "open": "×", "unknown": "?"}.get(r.state, "?")
        typer.secho(
            f"  {mark} {r.url}  {r.detail}",
            fg={"protected": "green", "open": "red"}.get(r.state, "yellow"),
        )

    # **「載りうる」と「確かめられなかった」を混ぜない**（原則5）。
    # デプロイ前はすべて unknown になるが、それは不備ではない。
    # ここで「効いていない」と言うと、直すものが無いのに直そうとする
    exposed = [r for r in results if r.state == access_mod.OPEN]
    unknown = [r for r in results if r.state == access_mod.UNKNOWN]

    if exposed:
        typer.secho(
            "\n検索避けが効いていない経路がある。"
            "site/static/_headers が dist/ に配られているか確認すること",
            fg="red",
            err=True,
        )
        raise typer.Exit(1)
    if unknown:
        typer.secho(
            "\n確かめられなかった経路がある。**効いていないとは限らない。**"
            "デプロイ前ならこれが正常で、出てから実行し直すこと",
            fg="yellow",
            err=True,
        )
        raise typer.Exit(2)
    typer.secho("\nすべての経路に X-Robots-Tag が付いている", fg="green")


@app.command("doctor")
def doctor_cmd(
    as_json: Annotated[bool, typer.Option("--json", help="機械可読で出す（コンソール用）")] = False,
) -> None:
    """いま何をすればいいかを1つだけ出す。

    運営者の作業は9件あるが依存関係があり、実際に着手できるのは常に1〜2件で
    ある。**全部を並べると全部が未完了に見える**ので、持っている鍵と生成物の
    状態から次の一手を1つに絞って出す。読むだけで何も書き換えない。
    """
    from .doctor import diagnose, render

    report = diagnose()
    if as_json:
        typer.echo(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        return
    typer.echo(render(report))


def main() -> None:
    try:
        app()
    except KeyboardInterrupt:
        typer.secho("中断しました", fg="yellow", err=True)
        sys.exit(130)


if __name__ == "__main__":
    main()


@app.command("index-members")
def index_members_cmd(
    population: Annotated[str, typer.Option("--population")] = "jp-nikkei225",
    title: Annotated[str, typer.Option("--title", help="Wikipedia の記事名")] = "日経平均株価",
) -> None:
    """株価指数の構成銘柄の一覧を、Wikipedia の記事から取り直す（CC BY-SA 4.0）。

    日経の指数サイトは使わない（利用規約が情報の蓄積と第三者提供を禁じる）。
    取れた件数が見込みと違えば書き換えない。
    """
    import datetime as _dt
    import urllib.parse

    import httpx

    from .p1_population.index_members import (
        WIKIPEDIA_RAW,
        load_derived,
        parse_wikipedia_constituents,
        write_member_list,
    )

    [d] = [x for x in load_derived() if x.id == population]
    url = WIKIPEDIA_RAW.format(title=urllib.parse.quote(title))
    resp = httpx.get(url, headers={"User-Agent": "mailauth-observatory"}, timeout=30)
    resp.raise_for_status()
    codes = parse_wikipedia_constituents(resp.text)
    if d.expected_size and len(codes) != d.expected_size:
        typer.echo(
            f"{len(codes)} 件しか取れなかった（見込み {d.expected_size}）。書き換えない",
            err=True,
        )
        raise typer.Exit(1)
    write_member_list(Path(d.member_list), sorted(codes), retrieved=_dt.date.today())
    typer.echo(f"{d.member_list} に {len(codes)} 件を書いた（出典: {url}）")


@app.command("group-domains")
def group_domains_cmd(
    max_lookups: Annotated[
        int, typer.Option("--max-lookups", help="1回に引く子会社名の上限")
    ] = 2000,
) -> None:
    """子会社名から gBizINFO で企業サイトのドメインを引く（グループ会社、BACKLOG 52）。

    商号が完全に一致する法人が1つだけのときだけ採る。上場会社の数字には混ぜない。
    """
    import json as _json

    from .config import credential
    from .p1_population import edinet_subsidiaries as subs
    from .p1_population import group_domains as grp
    from .paths import cache_root

    token = credential("MAILAUTH_GBIZINFO_TOKEN")
    if not token:
        typer.echo("MAILAUTH_GBIZINFO_TOKEN が無い", err=True)
        raise typer.Exit(2)
    search = grp.GbizNameSearch(token, cache_dir=cache_root() / "gbizinfo_names")
    data, stats = grp.scan(
        search,
        subs.read_csv(subs.SUBS_CSV),
        grp.read_csv(grp.GROUP_CSV),
        max_lookups=max_lookups,
        queried_with=grp.csv_query_version(grp.GROUP_CSV),
        places=subs.read_places(subs.SUBS_CSV),
    )
    grp.write_csv(grp.GROUP_CSV, data)
    typer.echo(_json.dumps(stats, ensure_ascii=False))


@app.command("koukoku-scan")
def koukoku_scan_cmd(
    entities: Annotated[Path, typer.Option("--entities", help="P1 の entities.parquet")],
    out: Annotated[Path, typer.Option("--out")] = Path("configs/domains/koukoku_domains.csv"),
    max_docs: Annotated[int, typer.Option("--max-docs", help="1回に読む有報の上限")] = 1200,
    subsidiaries_max: Annotated[
        int,
        typer.Option("--subsidiaries-max", help="子会社名を読む有報の上限（0 で読まない）"),
    ] = 0,
) -> None:
    """全社の最新の有報から、公告掲載方法の自社ドメインを読んで一覧にする（BACKLOG 46）。

    P2 がこの一覧を候補に使う。新しい有報が出た会社だけ読み直す。EDINET は API
    だけ、1秒に1本。鍵（MAILAUTH_EDINET_SUBSCRIPTION_KEY）が要る。
    """
    import datetime as _dt
    import json as _json

    import pandas as pd

    from .config import credential
    from .p1_population.edinet import USER_AGENT
    from .p1_population.edinet_koukoku import (
        EdinetKoukoku,
        live_api,
        load_vendors,
        read_scan,
        scan,
        write_scan,
    )
    from .paths import cache_root

    key = credential("MAILAUTH_EDINET_SUBSCRIPTION_KEY")
    if not key:
        typer.echo("MAILAUTH_EDINET_SUBSCRIPTION_KEY が無い", err=True)
        raise typer.Exit(2)
    frame = pd.read_parquet(entities)
    codes = [str(c) for c in frame.get("edinet_code", []) if isinstance(c, str) and c]
    reader = EdinetKoukoku(
        live_api(key, user_agent=USER_AGENT),
        lambda d, n, e: (None, "unused"),
        today=_dt.date.today(),
        cache_dir=cache_root() / "edinet" / "koukoku",
        vendors=load_vendors(),
    )
    data, stats = scan(reader, codes, read_scan(out), max_docs=max_docs)
    write_scan(out, data)
    stats["list_failed_days"] = reader.stats.list_failed_days
    if subsidiaries_max > 0:
        # **グループ会社の名前を別の一覧に残す**（BACKLOG 52）。上場会社の数字には
        # 混ぜない。公告の読み取りとはキャッシュを分け、有報ごとに1回だけ読む
        from .p1_population import edinet_subsidiaries as subs

        pairs = [
            (str(r["edinet_code"]), str(r["name"]) if isinstance(r.get("name"), str) else None)
            for _, r in frame.iterrows()
            if isinstance(r.get("edinet_code"), str) and r.get("edinet_code")
        ]
        places = subs.read_places(subs.SUBS_CSV)
        sub_data, sub_stats = subs.scan(
            reader, pairs, subs.read_csv(subs.SUBS_CSV), max_docs=subsidiaries_max,
            parsed_with=subs.csv_parser_version(subs.SUBS_CSV), places=places,
        )
        subs.write_csv(subs.SUBS_CSV, sub_data, places)
        sub_stats["with_prefecture"] = sum(
            1 for code, (_d, names, _o) in sub_data.items() for n in names if (code, n) in places
        )
        stats["subsidiaries"] = sub_stats
    typer.echo(_json.dumps(stats, ensure_ascii=False))


@app.command("drilldown")
def drilldown_cmd(
    run: RunOption = "",
    out: Annotated[
        Path | None,
        typer.Option("--out", help="書き出し先。既定は data/runs/<run_id>/tier2-drilldown.html"),
    ] = None,
) -> None:
    """第2層（個社名付き明細）を1枚の HTML に出す。**公開経路ではない。**

    `p8-publish` の第2層は、事前通知から最低30日の訂正期間と**アクセス
    制御**が揃うまで出せない。ここはその公開経路とは別で、**運営者が
    手元で見るため**のものである。

    書き出し先は Actions の成果物か手元のファイルに限る。**公開リポジトリの
    成果物は GitHub にログインしていれば誰でも取れる**が、中身は公開情報から
    作ったもので、それを承知で上げている（運営者の判断、2026-10-25）。
    **`site/` と `gold/` に書こうとしたら拒む** ── あの2つは公開経路
    そのもので、置いた瞬間にアクセス制御の内側ではなくなる。
    """
    from .drilldown import PublicPathRefused, write_report
    from .paths import run_dir

    run_id = validate_run_id(run or default_run_id())
    target = out or (run_dir(run_id) / "tier2-drilldown.html")
    try:
        path, n = write_report(run_id, target)
    except PublicPathRefused as e:
        typer.secho(f"書き出しを拒んだ: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(2) from e
    except FileNotFoundError as e:
        typer.secho(str(e), fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from e
    typer.echo(f"→ {path}（{n} 行）")
    typer.secho("  ⚠ 第2層（個社名付き明細）。社外に出さないこと", fg=typer.colors.YELLOW)
