"""法務・倫理の受け入れ基準（DESIGN.md 第9章）をコード検査で確認する。

これらはコメントで宣言するだけでは守られない。CI で機械的に落とす。
"""

from __future__ import annotations

import re

import pytest

from mailauth.paths import repo_root

#: 検査対象。テスト自身と、方針を説明している文書は除く。
SEARCH_GLOBS = [
    "src/**/*.py",
    "console/**/*.py",
    "console/frontend/src/**/*.ts*",
    "configs/**/*",
    # 公開サイトのページ。ここが外向きの文面そのものなので必ず含める
    "site/src/**/*.md",
    "site/src/**/*.js",
    "site/*.js",
]
EXCLUDE_PARTS = {"node_modules", "dist", ".venv", "__pycache__", ".observablehq"}


def _files():
    root = repo_root()
    for pattern in SEARCH_GLOBS:
        for path in root.glob(pattern):
            if not path.is_file():
                continue
            if EXCLUDE_PARTS & set(path.parts):
                continue
            yield path


def _read(path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return ""


def _effective_text(path) -> str:
    """コメントと docstring を除いた「実際に効く」部分だけを返す。

    「data_j.xls は使わない」と書いた方針の説明までを違反として拾ってしまうと、
    方針を明文化するほどテストが落ちるという逆立ちした状態になる。
    検査したいのは、実際に読みに行く URL やパスの値である。
    """
    text = _read(path)
    suffix = path.suffix.lower()

    if suffix == ".py":
        import ast

        try:
            tree = ast.parse(text)
        except SyntaxError:
            return text
        docstrings = set()
        for node in ast.walk(tree):
            if isinstance(
                node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
            ):
                body = getattr(node, "body", [])
                if (
                    body
                    and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)
                ):
                    docstrings.add(id(body[0].value))
        return "\n".join(
            n.value
            for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings
        )

    if suffix in {".yaml", ".yml"}:
        import yaml

        def scalars(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    yield str(k)
                    yield from scalars(v)
            elif isinstance(obj, list):
                for v in obj:
                    yield from scalars(v)
            elif obj is not None:
                yield str(obj)

        try:
            return "\n".join(scalars(yaml.safe_load(text)))
        except yaml.YAMLError:
            return text

    if suffix in {".ts", ".tsx"}:
        text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
        return re.sub(r"//.*", " ", text)

    # csv / txt / rq などは行頭コメントだけ落とす
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith(("#", "#+")))


#: 設定や文書で「使わない」と方針を書くこと自体は違反ではない。
#: 違反なのは実際に取りに行ける形（URL・パス）で書かれていること。
#: Python は _effective_text が docstring とコメントを落としたあとなので、
#: 文字列定数に出てきた時点で違反として扱う。
_PROSE_SUFFIXES = {".yaml", ".yml", ".md", ".csv", ".txt", ".rq"}


def _offenders(code_pattern: str, prose_pattern: str) -> list[str]:
    hits = []
    for p in _files():
        pattern = prose_pattern if p.suffix.lower() in _PROSE_SUFFIXES else code_pattern
        if re.search(pattern, _effective_text(p)):
            hits.append(str(p.relative_to(repo_root())))
    return hits


def test_jpx_data_file_is_never_referenced():
    """JPX の data_j.xls は商用二次利用が規約で禁止。非商用でも方針として使わない。"""
    offenders = _offenders(
        code_pattern=r"data_j\.xls|jpx\.co\.jp/markets/statistics-equities",
        # 文書側は、パス区切りに続く形か JPX の配布URLだけを違反とする
        prose_pattern=r"[/\\]data_j\.xls|jpx\.co\.jp/markets/statistics-equities",
    )
    assert offenders == [], f"JPX の銘柄一覧ファイルを参照している: {offenders}"


def test_fortune_com_is_never_fetched():
    """fortune.com はスクレイピングと二次利用を規約で禁止。"""
    offenders = [
        str(p.relative_to(repo_root()))
        for p in _files()
        if re.search(r"https?://[\w.]*fortune\.com", _effective_text(p))
    ]
    assert offenders == [], f"fortune.com にアクセスしうる記述がある: {offenders}"


def test_no_credentials_are_hardcoded():
    """認証情報は .env から読む。コードにも設定にも書かない。"""
    pattern = re.compile(
        r"(Subscription-Key|api[_-]?token|app[_-]?id)\s*[:=]\s*['\"][A-Za-z0-9]{16,}",
        re.IGNORECASE,
    )
    offenders = [
        str(p.relative_to(repo_root())) for p in _files() if pattern.search(_effective_text(p))
    ]
    assert offenders == [], f"認証情報がハードコードされている: {offenders}"


def test_dkim_l3_dictionary_stays_disabled():
    """Tatang 辞書は GPL-3.0。法務確認が済むまで L3 は無効のままにする。"""
    from mailauth.config import load_measure_config

    dkim = load_measure_config()["dkim"]
    assert dkim["l3_on_miss"] is False
    assert "l3_extended" not in dkim["layers"]
    assert dkim["l3_status"] == "planned"


def test_l3_selector_file_is_empty():
    from mailauth.config import load_selector_list

    assert load_selector_list("configs/dkim_selectors/l3_extended.txt") == []


def test_attribution_is_declared_for_every_enabled_population():
    """出典表記は公共データ利用規約1.0 / 政府標準利用規約2.0 の要件。"""
    from mailauth.config import list_populations

    for cfg in list_populations():
        if cfg.enabled:
            assert cfg.attribution, f"{cfg.id} に出典表記がない"


@pytest.mark.parametrize(
    "path",
    ["configs/dkim_selectors/l1_core.txt", "configs/measure.yaml"],
)
def test_configs_are_externalized_not_hardcoded(path):
    """原則7 ── 設定はコード外に出す。ファイルが実在することを確認する。"""
    assert (repo_root() / path).is_file()


def test_bronze_and_silver_are_not_committed():
    """git-scraping の履歴肥大化を避けるため data/runs/ は .gitignore に入れる。"""
    gitignore = (repo_root() / ".gitignore").read_text(encoding="utf-8")
    assert "data/runs/" in gitignore


# -- 公開サイトの表現上の規約（DESIGN.md P8） --------------------------------
#
# 断定的な語彙や順位付けは、実在企業の設定状態を名指しで公開する以上、
# 名誉毀損のリスクに直結する。文面はコードと同じ扱いで CI に通す。


def _site_pages():
    site = repo_root() / "site" / "src"
    if not site.is_dir():
        return []
    return [
        p
        for p in sorted(site.rglob("*.md"))
        if not EXCLUDE_PARTS & set(p.parts)
    ]


def test_site_pages_avoid_assertive_vocabulary():
    """「危険」「脆弱」等の断定と、A〜F グレードを使わない。"""
    from mailauth.p8_publish import vocabulary

    problems = []
    for path in _site_pages():
        for v in vocabulary.check(path.read_text(encoding="utf-8")):
            problems.append(
                f"{path.relative_to(repo_root())}: 「{v.term}」── {v.advice}"
            )
    assert problems == [], "公開ページの表現が規約に反している:\n  " + "\n  ".join(problems)


def test_site_shows_the_disclaimer_on_every_page():
    """限界の明示を常時表示する。フッタに入れて全ページに出す。"""
    from mailauth.p8_publish import vocabulary

    config = repo_root() / "site" / "observablehq.config.js"
    assert config.is_file(), "site/observablehq.config.js が無い"
    assert vocabulary.has_disclaimer(config.read_text(encoding="utf-8")), (
        f"フッタに「{vocabulary.DISCLAIMER}」が無い"
    )


def test_publish_config_keeps_tier2_disabled():
    """第2層は既定で無効。訂正期間を経ていない個社明細を出さない。"""
    from mailauth.config import load_yaml

    tier2 = load_yaml("configs/publish.yaml")["tier2"]
    assert tier2["enabled"] is False
    assert tier2["notified_on"] is None
    assert tier2["access_control_configured"] is False


def test_required_public_pages_exist():
    """DESIGN.md P8 の必須ページ。

    訂正申告と訂正履歴のページは**外していない**のではなく、**内部運用なので
    置いていない**。外部からの訂正申告を受け付けていないため、申告の受け口を
    公開しても応対できる先が無い。登録簿と審査期限の仕組みはコード側に
    残してあり（`mailauth corrections`、P8 の第2層ゲート）、第2層を外部に
    出す段になれば訂正窓口の常設が公益目的の立証材料になる（DESIGN.md 1.4）。
    そのとき公開ページを戻す。
    """
    names = {p.stem for p in _site_pages()}
    required = {
        "index",
        "methodology",
        "terms",
        "changelog",
        "data",
    }
    assert required <= names, f"必須ページが足りない: {sorted(required - names)}"


def test_site_data_is_not_committed():
    """gold を正本にする。同じ数字を二重に持つと片方だけ古くなる。"""
    gitignore = (repo_root() / ".gitignore").read_text(encoding="utf-8")
    assert "site/src/data/*.json" in gitignore
    assert "site/src/data/*.csv" in gitignore


def test_fortune_membership_is_not_reconstructed_as_a_population():
    """Fortune の順位は編集著作物。母集団として持たない。

    実測で所属リストが CC0 / CC BY-SA から500社規模で再構築できないことが
    分かっている。計測は us-all-listed で行い、リストが手に入ったら
    ビューとして重ねる（README「Fortune 500 は母集団ではなくビュー」）。
    """
    from mailauth.config import list_populations

    by_id = {c.id: c for c in list_populations()}
    for pid in ("us-fortune500", "global500"):
        assert by_id[pid].implemented is False, f"{pid} を母集団として有効にしている"
        assert "再構築できない" in (by_id[pid].blocked_by or ""), pid


def test_sec_user_agent_is_not_faked():
    """SEC は連絡先つきの User-Agent を必須としている。偽の値を埋めない。"""
    import re as _re

    offenders = [
        str(p.relative_to(repo_root()))
        for p in _files()
        if _re.search(
            r"User-Agent[\"']?\s*:\s*[\"'][^\"']*(example\.com|test@|noreply@)",
            _effective_text(p),
        )
    ]
    assert offenders == [], f"偽の連絡先を User-Agent に書いている: {offenders}"


def test_monthly_workflow_commits_even_without_changes():
    """60日自動停止対策（DESIGN.md Sprint 8）。

    GitHub Actions は60日間リポジトリに活動が無いと schedule を止める。
    データが変わらなかった月でも必ずコミットする必要がある。
    """
    workflow = repo_root() / ".github" / "workflows" / "monthly.yml"
    assert workflow.is_file(), "月次実行のワークフローが無い"
    text = workflow.read_text(encoding="utf-8")
    assert "--allow-empty" in text, "変更が無い月にコミットしない実装になっている"
    assert "schedule" in text and "cron" in text


def test_monthly_workflow_does_not_stop_at_the_first_failure():
    """途中で止めると manifest が揃わず、どこで何件落ちたか分からなくなる。"""
    text = (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(
        encoding="utf-8"
    )
    assert text.count("continue-on-error: true") >= 8, (
        "工程の途中で止まる実装になっている（原則4）"
    )
    # 最終的な成否は集約レポートで判断する
    assert "--fail-on-error" in text


def test_monthly_workflow_reads_credentials_from_secrets():
    """認証情報をワークフローに直書きしない。"""
    import re as _re

    text = (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(
        encoding="utf-8"
    )
    for line in text.splitlines():
        if _re.search(r"MAILAUTH_\w+:\s*\S", line):
            assert "secrets." in line, f"認証情報が直書きされている: {line.strip()}"


def test_the_changelog_is_generated_before_the_publish_gate():
    """changelog はサイトのページなので P8 の語彙検査を通る必要がある。

    P8 のあとに書き換えると、検査を通っていない文面が公開される。
    """
    text = (repo_root() / ".github/workflows/monthly.yml").read_text(encoding="utf-8")
    assert "mailauth changelog" in text
    assert text.index("mailauth changelog") < text.index("p8-publish"), (
        "changelog の生成が P8 より後になっている"
    )


def test_the_deploy_workflow_runs_the_publish_gate_first():
    """P8 を通さずにデプロイしない。

    第1層に個社特定情報が混ざっていないか、ページに断定的な語彙が無いかを
    P8 が機械的に弾いている。ビルドだけしてデプロイすると素通りする。
    """
    workflow = repo_root() / ".github" / "workflows" / "deploy.yml"
    assert workflow.is_file(), "デプロイのワークフローが無い"
    text = workflow.read_text(encoding="utf-8")
    assert "p8-publish" in text
    assert text.index("p8-publish") < text.index("pages deploy"), (
        "P8 の検査がデプロイより後になっている"
    )


def test_the_deploy_workflow_does_nothing_without_secrets():
    """認証情報を入れる前に動くと、検査前の状態が出る可能性がある。"""
    text = (repo_root() / ".github" / "workflows" / "deploy.yml").read_text(
        encoding="utf-8"
    )
    assert "ready=false" in text
    assert text.count("steps.gate.outputs.ready == 'true'") >= 4


def test_the_notification_module_has_no_sending_path():
    """**通知はコードが勝手に始めてよいものではない。**

    DESIGN.md Sprint 9 が求めるのは通知の運用であって、無人送信ではない。
    送信経路が生えたらここで落ちる。「特定電子メール」の整理も、送信の
    可否を人が判断していることに依存している。
    """
    import re as _re

    root = repo_root() / "src" / "mailauth" / "p9_notify"
    assert root.is_dir()
    for path in sorted(root.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        # SMTP を開く経路が無いこと
        assert "smtplib" not in text, f"{path.name} が smtplib を参照している"
        assert not _re.search(r"\bsend_message\b|\bsendmail\b", text), (
            f"{path.name} に送信の呼び出しがある"
        )


def test_the_notification_body_excludes_sales_content():
    """営業要素を一切排除する（DESIGN.md Sprint 9）。

    広告宣伝性がなければ特定電子メール法の「特定電子メール」には当たらないと
    整理できるが、その整理は文面が実際にそうであることに依存している。
    """
    from mailauth.p9_notify import template

    assert template.SALES_TERMS, "営業要素の検査語が空になっている"
    body = "SPF の設定についてご提案があります"
    assert template.check_sales_terms(body), "営業要素の検査が効いていない"


def test_the_notification_url_must_be_on_the_senders_own_domain():
    """検証可能な正規ドメイン上の URL を必ず含める（DESIGN.md Sprint 9）。

    日本市場では「不審メール扱いされるリスク」が最初の障壁である。
    差出人と本文の URL のドメインが違えば、それ自体が不審メールの特徴になる。
    """
    from mailauth.p9_notify import template

    findings = [template.Finding(code="x", statement="SPF レコードを観測しました")]
    for bad in ("http://obs.example.org/x", "https://elsewhere.test/x"):
        try:
            template.render(
                "target-example.jp",
                findings,
                sender_domain="obs.example.org",
                detail_url=bad,
                method_url="https://obs.example.org/method",
                correction_contact="c@obs.example.org",
                measured_month="2026-08",
            )
        except template.TemplateError:
            continue
        raise AssertionError(f"{bad} が通ってしまった")


def test_the_optout_registry_is_permanent():
    """**断られた相手は恒久的に対象外にする。**

    「1年経ったからまた送る」を可能にする列を作ると、いつか誰かが使う。
    """
    from mailauth.p9_notify import optout

    assert "expires" not in optout.COLUMNS
    assert not hasattr(optout, "remove")


def test_notification_is_disabled_in_the_shipped_config():
    """同梱の設定では通知が動かない（第2層と同じ考え方）。"""
    import yaml

    raw = yaml.safe_load(
        (repo_root() / "configs" / "publish.yaml").read_text(encoding="utf-8")
    )
    notify = raw.get("notify") or {}
    assert notify.get("sender_domain") is None
    assert notify.get("detail_url") is None
    assert int(notify.get("correction_days") or 0) >= 30


def test_the_correction_window_is_at_least_thirty_days_everywhere():
    """事前通知後、最低30日（推奨60日）の訂正期間（DESIGN.md P8）。"""
    from mailauth.p9_notify import template

    assert template.CORRECTION_DAYS_MINIMUM == 30
    assert template.CORRECTION_DAYS_RECOMMENDED == 60


def test_the_exclusion_promise_is_machine_enforced():
    """公開サイトが「計測対象から外す依頼には応じます」と書いている。

    **効いていない約束は、書いていない約束より悪い。** 除外リストが
    P2 / P3 / P4 のそれぞれで参照されていることを確かめる。
    """
    src = repo_root() / "src" / "mailauth"
    for phase in ("p2_candidates", "p3_domains", "p4_measure"):
        text = (src / phase / "runner.py").read_text(encoding="utf-8")
        assert "load_exclusions" in text, f"{phase} が除外リストを読んでいない"
        assert "require_available" in text, (
            f"{phase} が読めない除外リストで止まらない"
        )


def test_exclusion_and_notification_optout_are_separate_registries():
    """「連絡は不要だが計測は構わない」を潰さない。"""
    from mailauth import exclusions
    from mailauth.p9_notify import optout

    assert exclusions.DEFAULT_PATH != optout.DEFAULT_PATH
    for path in (exclusions.DEFAULT_PATH, optout.DEFAULT_PATH):
        assert (repo_root() / path).is_file(), f"{path} が無い"


def test_neither_registry_can_expire_a_request():
    """断りにも除外にも期限を設けない。**恒久的に扱う。**"""
    from mailauth import exclusions
    from mailauth.p9_notify import optout

    for columns in (exclusions.COLUMNS, optout.COLUMNS):
        assert not any("expire" in c for c in columns)


def _documented_columns() -> list[str]:
    """data.md の「列の意味」表の1列目に書いてある列名を拾う。"""
    import re as _re

    text = (repo_root() / "site" / "src" / "data.md").read_text(encoding="utf-8")
    out: list[str] = []
    for line in text.splitlines():
        m = _re.match(r"^\|\s*`([a-z0-9_]+)`\s*\|", line)
        if m:
            out.append(m.group(1))
    return out


def test_the_documented_columns_exist_in_the_schema():
    """公開ページの列の説明がスキーマと食い違わないこと。

    **列名を変えたら、その表は読み手に対する嘘になる。** ダウンロードした
    CSV に無い列の説明を読ませることになるので、機械で縛る。
    """
    from mailauth.contracts import (
        STATS_BY_SECTOR_ARROW_SCHEMA,
        STATS_OVERALL_ARROW_SCHEMA,
    )

    known = {f.name for f in STATS_OVERALL_ARROW_SCHEMA} | {
        f.name for f in STATS_BY_SECTOR_ARROW_SCHEMA
    }
    documented = _documented_columns()
    assert documented, "data.md の列の表を読めていない"
    missing = [c for c in documented if c not in known]
    assert not missing, f"data.md が実在しない列を説明している: {missing}"


def test_the_download_links_point_at_files_p8_writes():
    """**壊れたダウンロードリンクを公開しない。**

    `site/src/data/` は P8 の生成物でコミットしないため、サイトのビルド時の
    リンク検証では捕まらない。ここで縛る。
    """
    import re as _re

    text = (repo_root() / "site" / "src" / "data.md").read_text(encoding="utf-8")
    linked = set(_re.findall(r'href="data/([A-Za-z0-9_.]+)"', text))
    assert linked, "data.md のダウンロードリンクを読めていない"

    # P8 が書くもの（p8_publish.runner._write_site_data）
    written = {"meta.json"}
    for name in ("stats_overall", "stats_by_sector"):
        for ext in ("json", "csv"):
            written.add(f"{name}.{ext}")

    unknown = sorted(linked - written)
    assert not unknown, f"P8 が書かないファイルへのリンクがある: {unknown}"


def test_the_published_formats_cover_the_download_links():
    """publish.yaml の formats を狭めたらリンクが壊れることを検知する。"""
    import yaml

    cfg = yaml.safe_load(
        (repo_root() / "configs" / "publish.yaml").read_text(encoding="utf-8")
    )
    formats = set((cfg.get("tier1") or {}).get("formats") or [])
    assert {"json", "csv"} <= formats, (
        "data.md が json と csv のリンクを出しているので formats から外せない"
    )


def test_committed_gold_has_a_plausible_population_size():
    """**gold は公開データセット（CC0）である。** 開発中の実行結果を
    コミットしてしまうと、公開している時系列に嘘の月が混ざる。

    実際に混ざりかけた。フィクスチャの17社に実ドメインを差した検証用の
    実行結果が `jp-all-listed`（実際は約3,830社）として gold に入り、
    `git add -A` で拾われた。**総数を見れば機械で弾ける。**

    件数の範囲は母集団の設定（acceptance）から取る。設定を持たない
    母集団は検査しない（下限を勝手に決めない）。
    """
    import re as _re

    import yaml

    from mailauth.io import read_parquet

    gold = repo_root() / "gold"
    months = sorted(
        d for d in gold.iterdir() if d.is_dir() and _re.match(r"^month=\d{4}-\d{2}$", d.name)
    ) if gold.is_dir() else []
    if not months:
        pytest.skip("コミットされた gold がまだ無い")

    ranges: dict[str, tuple[int, int]] = {}
    for path in sorted((repo_root() / "configs" / "populations").glob("*.yaml")):
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        acceptance = cfg.get("acceptance") or {}
        low, high = acceptance.get("expected_count_min"), acceptance.get("expected_count_max")
        if cfg.get("id") and low and high:
            ranges[str(cfg["id"])] = (int(low), int(high))

    problems: list[str] = []
    for month in months:
        frame = read_parquet(month / "stats_overall.parquet")
        if frame is None:
            continue
        for row in frame.to_dict(orient="records"):
            population = str(row.get("population_id") or "")
            expected = ranges.get(population)
            if not expected:
                continue
            n = int(row.get("total_entities") or 0)
            if not expected[0] <= n <= expected[1]:
                problems.append(
                    f"{month.name} の {population} が {n} 社（想定 "
                    f"{expected[0]}〜{expected[1]}）。開発中の実行結果では？"
                )
    assert not problems, "\n".join(problems)


def test_the_data_license_is_declared_consistently():
    """**公開データのライセンスは1箇所を変えて済む話ではない。**

    `publish.yaml` を変えてもサイトの文面と LICENSE-DATA が古いままなら、
    受け取った人はどちらを信じればよいか分からない。CC0 は引き継ぎ可能性の
    ための選択なので、権利付与が曖昧になると目的そのものが崩れる。

    出力データのライセンスは CC0 1.0（DESIGN.md 第11章で決定済み）。
    """
    import yaml

    declared = (
        yaml.safe_load(
            (repo_root() / "configs" / "publish.yaml").read_text(encoding="utf-8")
        ).get("tier1")
        or {}
    ).get("license")
    assert declared == "CC0-1.0", f"publish.yaml の宣言が CC0-1.0 でない: {declared}"

    # データ用のライセンスファイルが実在し、CC0 の正文を含むこと
    data_license = repo_root() / "LICENSE-DATA"
    assert data_license.is_file(), "LICENSE-DATA が無い（権利付与を明示していない）"
    text = data_license.read_text(encoding="utf-8")
    assert "CC0 1.0 Universal" in text
    # 正文が入っていること（リンクだけでは権利付与にならない）
    assert "Statement of Purpose" in text
    # **コードとデータの境界を明示する。** LICENSE は Apache-2.0
    assert "Apache-2.0" in text
    assert (repo_root() / "LICENSE").is_file()

    # OpenINTEL を混ぜると継承条項が波及しうる、という注意が残っていること
    assert "OpenINTEL" in text

    # サイトと gold の README が同じことを言っていること
    for path in ("site/src/terms.md", "gold/README.md"):
        page = (repo_root() / path).read_text(encoding="utf-8")
        assert "CC0" in page, f"{path} がライセンスに触れていない"


def test_the_design_records_the_license_decision():
    """判断待ちのまま公開データのライセンスが確定している状態を作らない。"""
    design = (repo_root() / "DESIGN.md").read_text(encoding="utf-8")
    section = design.split("## 11. 未解決事項")[1]
    open_table = section.split("### 決定済み")[0]
    assert "出力データのライセンス" not in open_table, (
        "DESIGN の未解決事項に残っている。決定したなら決定済みへ移すこと"
    )
    assert "CC0 1.0。" in section


def test_the_owner_runbook_references_things_that_exist():
    """OWNER-TASKS.md が実在しないパスや secret 名を指していないこと。

    **運営者が読んで手を動かす文書なので、古くなると作業が止まる。**
    ファイルを移したときにここで落ちる。
    """
    import re as _re

    runbook = repo_root() / "OWNER-TASKS.md"
    assert runbook.is_file(), "OWNER-TASKS.md が無い"
    text = runbook.read_text(encoding="utf-8")

    # バッククォートで囲まれた configs/ 以下のパスは実在すること
    missing = [
        p
        for p in sorted(set(_re.findall(r"`(configs/[A-Za-z0-9_./-]+)`", text)))
        if not (repo_root() / p).exists()
    ]
    assert not missing, f"実在しないパスを指している: {missing}"

    # 挙げている secret / 環境変数の名前が、実際にどこかで読まれていること。
    # **誰も読まない名前を登録させると、運営者の作業がまるごと無駄になる。**
    # ワークフローが `secrets.X` として読むか、コードが環境変数として読むか、
    # どちらかであればよい（前者はワークフロー用、後者は手元で流す用）
    workflows = "".join(
        p.read_text(encoding="utf-8")
        for p in sorted((repo_root() / ".github" / "workflows").glob("*.yml"))
    )
    sources = "".join(
        p.read_text(encoding="utf-8") for p in sorted((repo_root() / "src").rglob("*.py"))
    )
    declared = set(_re.findall(r"`((?:CLOUDFLARE|R2|BACKUP|MAILAUTH)_[A-Z0-9_]+)`", text))
    unused = sorted(
        s for s in declared if f"secrets.{s}" not in workflows and f'"{s}"' not in sources
    )
    assert not unused, f"どこからも読まれていない名前を挙げている: {unused}"

    # 挙げている CLI サブコマンドが実在すること
    from mailauth.cli import app

    names = {
        c.name for c in getattr(app, "registered_commands", []) if getattr(c, "name", None)
    }
    referenced = set(_re.findall(r"mailauth ([a-z0-9-]+)", text))
    unknown = sorted(referenced - names - {"p1-population"})
    assert not unknown, f"存在しないサブコマンドを挙げている: {unknown}"


def test_the_public_site_does_not_expose_the_repository_url():
    """公開サイトにリポジトリの URL を出さない。

    **内部運用のリポジトリなので、URL そのものを公開したくない。**
    「コードはここ」と書いてリンクを張るのは透明性としては筋がいいが、
    それは公開リポジトリを前提にした話で、ここでは前提が違う。

    生成物（site/dist）ではなく**ソース側**を検査する。dist はビルドの
    たびに作り直され、依存パッケージの package.json 由来の URL も混ざる
    ため、自分が書いた文面だけを対象にする。
    """
    site_src = repo_root() / "site" / "src"
    targets = [
        *site_src.glob("*.md"),
        *(site_src / "components").glob("*.js"),
        repo_root() / "site" / "observablehq.config.js",
    ]
    assert targets, "検査対象が1つも無い"

    problems: list[str] = []
    for path in targets:
        text = path.read_text(encoding="utf-8")
        for i, line in enumerate(text.splitlines(), 1):
            if "github.com" in line.lower():
                problems.append(f"{path.name}:{i}: {line.strip()[:80]}")
    assert not problems, "公開サイトにリポジトリの URL がある:\n  " + "\n  ".join(problems)


#: 公開リポジトリに出してはいけない、運営者を特定する文字列（base64）。
#:
#: **ここに平文で書くと、この検査ファイル自体が公開の置き場所になる。**
#: 消そうとしている文字列を、消すための検査に書き込んでしまっては意味が
#: 無い。GitHub の検索にも引っかかる。隠しているのではなく、**この1ファイル
#: だけ例外にしないため**に符号化している（例外にすると、検査が自分自身を
#: 見逃す構造になる）。
#:
#: 2026-09-24 に public にした際、`DESIGN.md` の本文に漢字の実名が、
#: `research-dossier.html.html` に「〜さん」呼びが入っていた。どちらも
#: 削除した。
#:
#: **運営者が出すと決めたものは、この一覧に入れない。** 現時点では
#: `pyproject.toml` の `authors`（ローマ字表記）と、
#: `configs/publish.yaml` の Cloudflare Access 用メールドメインの2つ。
#: ここで止めるのは、**文書の地の文に紛れ込んだもの**である。
#:
#: GitHub のアカウント名は**意図的に入れていない。** public にした時点で
#: URL そのものが公開されるので、User-Agent から消しても意味が無く、消すと
#: 問い合わせ先が無くなる（crt.sh への礼儀として残している）。
_OWNER_IDENTIFYING_B64 = (
    "6ZqF6YeO",
    "bWtpLmNvLmpw",
    "5LiJ5LqV",
    "TWl0c3Vp",
)


def owner_identifying_strings() -> list[str]:
    import base64 as _b64

    return [_b64.b64decode(s).decode() for s in _OWNER_IDENTIFYING_B64]


#: 運営者の名前の検査から外すもの。
#:
#: **このシステムは国内上場企業を計測する。** 一覧に挙げた社名は、
#: そのまま計測対象でもある。計測データや手動辞書に社名が出るのは
#: 当たり前であって、運営者の所属とは何の関係も無い。そこで落とすと、
#: 検査が「正しい仕事をした結果」に対して毎回鳴ることになり、やがて
#: 誰も見なくなる。
#:
#: （この説明文に社名を例として書いたら、この検査自身に捕まった。
#: 効いていることの確認にはなった）
#:
#: 止めたいのは**文書の地の文に紛れ込んだもの**なので、データは見ない。
_DATA_OR_NOISE = (
    "configs/domains/",  # 手動のドメイン辞書。社名が入る
    "configs/worklist/",  # 同定の作業リスト
    "configs/industry/",  # 業種分類の対応表
    "gold/",  # 集計結果
    "tests/fixtures/",  # 実データを模したもの
)


def _is_data_or_noise(rel: str) -> bool:
    # package-lock.json の integrity は base64 なので偶然一致する
    if rel.endswith(".lock") or rel.endswith("package-lock.json"):
        return True
    # CSV / Parquet は計測の中身。社名が入って当然
    if rel.endswith((".csv", ".parquet", ".tsv")):
        return True
    return rel.startswith(_DATA_OR_NOISE)


def test_the_repository_does_not_name_its_operator():
    """**公開リポジトリに運営者の実名と所属を残さない。**

    一度 public にすると取り返しがつかない（誰かの手元に clone が残る）。
    書き戻しはレビューで見落とされやすいので、検査で止める。

    所属を示すものを特に警戒する。実名は本人の判断で出せるが、
    **勤務先が結びつくと本人の判断の範囲を超える。**
    """
    import subprocess

    tracked = subprocess.run(
        ["git", "ls-files"], cwd=repo_root(), capture_output=True, text=True, check=True
    ).stdout.split()
    needles = owner_identifying_strings()

    hits: list[str] = []
    for rel in tracked:
        if _is_data_or_noise(rel):
            continue
        path = repo_root() / rel
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        hits += [f"{rel}: {n}" for n in needles if n in text]

    assert not hits, "運営者を特定する文字列が入っている:\n  " + "\n  ".join(hits)


def test_the_operator_check_actually_matches_something():
    """符号化を間違えると、**何も探さない検査**が静かに通り続ける。"""
    needles = owner_identifying_strings()
    assert len(needles) == len(_OWNER_IDENTIFYING_B64)
    assert all(n and n.strip() == n for n in needles)
    # 実在の文字列であることを、復号した値だけで確かめる
    assert any(len(n) == 2 for n in needles), "日本語の姓が入っていない"
    assert any("@" not in n and "." in n for n in needles), "ドメインが入っていない"


#: Observable Framework が自前で持っている部品のクラス名。
#:
#: **ここと同じ名前を styles.css で使うと、向こうの装飾が乗ってくる。**
#: 実際に `.note` でぶつかった。Framework の `.note` は ::before で
#: 「Note」という文字を差し込み、枠と 1rem 2rem の余白まで付けるので、
#: 数値盤の小さな注記が、いきなり注記ボックスとして描かれた。
#: 名前を変えるだけで直るが、**気付くのは画面を見たときだけ**である。
FRAMEWORK_COMPONENT_CLASSES = frozenset(
    {"note", "tip", "warning", "caution", "card", "grid", "observablehq"}
)


def _site_css() -> str:
    return (repo_root() / "site" / "src" / "styles.css").read_text(encoding="utf-8")


def test_the_site_css_does_not_reuse_framework_component_class_names():
    import re as _re

    # `.name {` や `.name,` の形で自前に定義しているクラスを拾う。
    # 子孫セレクタ（`.readout .label`）の右側も対象にする
    defined = set(_re.findall(r"\.([a-z][a-z0-9-]*)\b", _site_css()))
    clash = sorted(defined & FRAMEWORK_COMPONENT_CLASSES)
    assert not clash, (
        f"Observable Framework の部品と同じクラス名を使っている: {clash}。"
        "向こうの装飾が乗るので別の名前にすること"
    )


#: 合格・要改善・未対応の3段階に使う色。**計器の意匠に流用しない。**
EVALUATIVE_COLOR_VARS = ("--pass", "--attention", "--absent")


def test_the_coverage_ring_does_not_use_evaluative_colors():
    """**リングが緑や赤に変わると、見た人はそれを成績として読む。**

    観測できた割合は「この計測がどこまで届いたか」であって達成度ではない。
    色で評価に見せると、DESIGN.md P8 が禁じている総合グレードの表示と
    実質同じものになる。リングは読み取り色1色で描く。
    """
    import re as _re

    gauge = (repo_root() / "site" / "src" / "components" / "gauge.js").read_text(encoding="utf-8")
    # コメントは対象外。**書いてはいけない理由の説明まで弾かない**
    code = _re.sub(r"//.*", "", gauge)
    used = [v for v in EVALUATIVE_COLOR_VARS if v in code]
    assert not used, f"リングに意味色を使っている: {used}"

    # CSS 側（.coverage 配下）も同じ
    block = _re.search(r"\.coverage\b.*?(?=\n/\* -|\Z)", _site_css(), _re.S)
    assert block, ".coverage の定義が見つからない"
    used = [v for v in EVALUATIVE_COLOR_VARS if v in block.group(0)]
    assert not used, f".coverage に意味色を使っている: {used}"


def test_the_site_does_not_offer_a_search_that_cannot_find_anything():
    """**検索は出さない**（運営者の判断、2026-09-29）。

    索引に入るのはページの地の文だけである。人が探すもの ── ベンダー名・
    企業名・数字 ── は実行時に JSON から描いているので、**一度も索引に
    入らない。** 実測で `IIJ` も `Microsoft` も `HENNGE` も 0 件だった。

    しかも日本語版で打つと英語版のページが混ざって出ていた。一覧は言語で
    絞っているのに、検索だけ素通りしていた。

    ページは8つで左の一覧に常に全部出ている。**探す必要が無い。**
    何も返ってこない入口は読み手の手を止めるだけで、#72 で意味の無い
    チェックボックスを外したのと同じ理由で置かない。

    以前は Alt-K のショートカットを補う処理を入れていた（Framework の
    ハンドラが Alt を除外していて、表示どおりに押しても何も起きなかった）。
    **検索ごと消したので、補う対象も無い。**
    """
    import re as _re

    config = (repo_root() / "site" / "observablehq.config.js").read_text(
        encoding="utf-8"
    )
    assert _re.search(r"^\s*search:\s*false\s*,", config, _re.M), (
        "検索を出さない設定になっていない"
    )

    chrome = (repo_root() / "site" / "src" / "chrome.js").read_text(encoding="utf-8")
    assert "fixSearchShortcut" not in chrome, (
        "検索が無いのにショートカットを補う処理が残っている"
    )


def test_the_site_shows_one_navigation_not_two():
    """行き先は左の一覧ひとつだけにする。

    同じ行き先が画面の両端にあると、どちらを見ればよいかを読むたびに
    考えることになるので、Framework の右の目次は出さない。

    左の一覧に節を一段下げて出す作り（ドリルダウン）も一度入れたが、
    **運営者の判断でやめた** ── 行き先が増えるほど一覧が縦に伸び、
    左側が重くなる。節は本文の見出しを見れば分かる。戻すと目次が
    二重になるので、消えたままであることを縛る。
    """
    config = (repo_root() / "site" / "observablehq.config.js").read_text(encoding="utf-8")
    assert "toc: false" in config, "右の目次が有効になっている"

    chrome = (repo_root() / "site" / "src" / "chrome.js").read_text(encoding="utf-8")
    css = (repo_root() / "site" / "src" / "styles.css").read_text(encoding="utf-8")
    for name, text in (("chrome.js", chrome), ("styles.css", css)):
        # **コメントは対象外。** やめた経緯の説明まで弾かない
        code = _re_strip_comments(text)
        assert "section-links" not in code, (
            f"{name} にドリルダウンの指定が残っている。一覧を縦に伸ばさない方針"
        )


def _re_strip_comments(text: str) -> str:
    """`//` と `/* */` を落とす。JS と CSS の両方で使う。"""
    import re as _re

    return _re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=_re.S)


def test_the_bottom_controls_are_stacked_not_side_by_side():
    """切り替えを横に並べると、2つで一覧の幅をほぼ使い切る。

    **左側が重くなる**ので縦に積む（運営者の指摘）。各行は中身のぶんで
    済み、一覧の幅を決めるのが切り替えではなくページ名になる。
    """
    import re as _re

    css = (repo_root() / "site" / "src" / "styles.css").read_text(encoding="utf-8")
    blocks = _re.findall(r"\.chrome-controls\s*\{(.*?)\}", css, _re.S)
    assert blocks, ".chrome-controls の定義が見つからない"
    body = "\n".join(blocks)
    assert _re.search(r"flex-direction:\s*column", body), (
        "切り替えを縦に積んでいない。横に並ぶと一覧の幅を使い切る"
    )
    assert not _re.search(r"flex-wrap:\s*wrap", body), (
        "flex-wrap が残っている。縦積みと噛み合わず、幅次第で横に戻る"
    )


def test_the_build_reference_is_shown_but_never_guessed():
    """何から組んだかを下端に出す（`Build #49`）。

    **分からないときは出さない。** 空の meta を置くと「Build 」だけが並ぶし、
    適当な値を埋めると、どの版を見ているのか分からなくなる方が悪い。

    **リンクにはしない。** 公開サイトにリポジトリの URL は出さない方針で、
    番号だけなら住所にはならない。
    """
    import re as _re

    config = (repo_root() / "site" / "observablehq.config.js").read_text(encoding="utf-8")
    assert "mailauth-build" in config, "ビルドの表示を埋める処理が無い"
    assert _re.search(r"BUILD_REF\s*\?", config), (
        "取れなかった場合に meta を出さない分岐が無い。"
        "空の meta を置くと「Build 」だけが出る"
    )
    # 受け取った値をそのまま属性に入れない
    assert _re.search(r"replace\(/\[\^#A-Za-z0-9._/-\]/g", config), (
        "MAILAUTH_BUILD_REF を絞り込んでいない。HTML の属性に入る値である"
    )

    chrome = (repo_root() / "site" / "src" / "chrome.js").read_text(encoding="utf-8")
    assert 'meta[name="mailauth-build"]' in chrome, "chrome.js が表示を読んでいない"
    assert _re.search(r"if\s*\(!ref\)\s*return null", chrome), (
        "取れなかったときに行ごと出さない分岐が無い"
    )
    block = _re.search(r"function buildRefLine\(\)\s*\{(.*?)\n\}", chrome, _re.S)
    assert block, "buildRefLine が見つからない"
    assert "createElement(\"a\"" not in block.group(1) and "href" not in block.group(1), (
        "ビルドの表示をリンクにしている。公開サイトにリポジトリの URL は出さない"
    )


#: 配色ごとに定義しなければならない色。**片方に無いと、その配色で
#: 前の配色の値が残る**（暗い地の文字色が白いまま明るい地に出る等）。
PALETTE_TOKENS = (
    "--bg", "--bg-deep", "--panel", "--panel-alt", "--rule", "--rule-soft",
    "--ink", "--ink-strong", "--dim", "--faint",
    "--accent", "--accent-dim", "--accent-bg", "--accent-glow",
    "--pass", "--attention", "--absent", "--neutral",
    # 時系列の3本。片方の配色に無いと、その配色でだけ線の色が消える
    "--series-1", "--series-2", "--series-3",
)


def test_both_color_schemes_define_the_whole_palette():
    """**片方の配色で色が1つ抜けると、そこだけ前の配色の値が残る。**

    暗い地のための文字色が明るい地に出ると読めない。見落としやすく、
    しかも「その配色で開いた人」にしか見えない。
    """
    import re as _re

    css = (repo_root() / "site" / "src" / "styles.css").read_text(encoding="utf-8")

    def tokens_in(selector: str) -> set[str]:
        # **同じセレクタの塊が複数ある。** 最初の1つだけ見ると、
        # `color-scheme` だけの塊を拾って「色が全部無い」と誤検出する
        blocks = _re.findall(_re.escape(selector) + r"\s*\{(.*?)\}", css, _re.S)
        assert blocks, f"{selector} の定義が見つからない"
        found: set[str] = set()
        for body in blocks:
            found |= set(_re.findall(r"(--[a-z0-9-]+)\s*:", body))
        return found

    # 引数に `{` を含めない。**正規表現側で足している**
    dark = tokens_in(":root")
    light_attr = tokens_in(':root[data-theme="light"]')
    missing = [t for t in PALETTE_TOKENS if t not in dark]
    assert not missing, f"暗い配色に無い色がある: {missing}"
    missing = [t for t in PALETTE_TOKENS if t not in light_attr]
    assert not missing, f"明るい配色に無い色がある: {missing}"

    # 端末の設定で明るい配色になる経路も同じ色を持つこと。
    # **属性を付けた場合だけ直して、こちらを忘れる**のが起きやすい
    assert ":root:not([data-theme=\"dark\"])" in css, (
        "端末の設定が明るいときの指定が無い。"
        "属性で選んだ場合しか効かないと、何も選んでいない人に届かない"
    )


def _jp_pages() -> set[str]:
    root = repo_root() / "site" / "src"
    return {p.stem for p in root.glob("*.md")}


def _en_pages() -> set[str]:
    root = repo_root() / "site" / "src" / "en"
    return {p.stem for p in root.glob("*.md")}


def test_every_page_exists_in_both_languages():
    """**言語の切り替えは道の形で決めている**（`/x` ↔ `/en/x`）。

    対応表を持たないので、片方にしか無いページがあると切り替えが
    404 に飛ぶ。ページを足すときは両方に足す。
    """
    only_ja = sorted(_jp_pages() - _en_pages())
    only_en = sorted(_en_pages() - _jp_pages())
    assert not only_ja, f"日本語にしか無いページ: {only_ja}"
    assert not only_en, f"英語にしか無いページ: {only_en}"


def test_english_pages_carry_the_english_disclaimer():
    """**限界の明示は言語ごとに要る。**

    設定ファイルのフッタは日本語なので、英語ページは front matter で
    自分のフッタを持つ。片方だけ限界の明示が無いと、その言語で読んだ人は
    制約を知らないまま数字を受け取ることになる。
    """
    from mailauth.p8_publish import vocabulary

    missing = []
    for path in sorted((repo_root() / "site" / "src" / "en").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        head = text.split("---", 2)[1] if text.startswith("---") else ""
        if not vocabulary.has_disclaimer(head, "en"):
            missing.append(path.name)
    assert not missing, (
        f"英語ページのフッタに限界の明示が無い: {missing}。"
        f"front matter に footer を書くこと（{vocabulary.DISCLAIMERS['en']}）"
    )


def test_the_language_switch_does_not_keep_a_lookup_table():
    """対応表を持つと、ページを足したときに片方だけ増えて切り替えが壊れる。

    道の形（`/en/` を足すか外すか）で決めていること。
    """
    chrome = (repo_root() / "site" / "src" / "chrome.js").read_text(encoding="utf-8")
    assert "counterpartPath" in chrome, "もう片方の言語の住所を求める処理が無い"
    assert "/en" in chrome, "道の形で判定していない"


def test_the_sidebar_is_not_hidden_when_scripts_do_not_run():
    """**JS が動かない環境で行き先が1つも見えなくなるのを防ぐ。**

    一覧は日英の両方を出力しており、絞り込みを待つあいだ隠している。
    その指定が `data-js`（theme-boot.js が付ける）に掛かっていないと、
    スクリプトが動かない環境では隠れたままになる。
    """
    css = (repo_root() / "site" / "src" / "styles.css").read_text(encoding="utf-8")
    assert ":root[data-js] #observablehq-sidebar > ol" in css, (
        "一覧を隠す指定が data-js に掛かっていない"
    )
    assert ":root[data-nav-ready] #observablehq-sidebar > ol" in css, (
        "絞り込み後に見せる指定が無い"
    )
    boot = (repo_root() / "site" / "src" / "theme-boot.js").read_text(encoding="utf-8")
    assert "data-js" in boot, "theme-boot.js が data-js を付けていない"


def test_the_bottom_controls_are_not_buried_under_the_search_overlay():
    """**左下の切り替えが押せなかった原因を、二度と踏まないための検査。**

    Framework の `#observablehq-search-results` は
    `position:absolute; top:6.5rem; bottom:0` で、**中身が空のときも
    サイドバーの下端まで伸びている。** 検索していないときは透明な板が
    乗っているだけで、下端に何も置かなければ無害だった。切り替えを
    下端に置いた瞬間、その下敷きになって指が届かなくなる。

    手当ては2段構え。**片方だけでは足りない。**

      1. 空のときは当たり判定を外す（検索していないとき）
      2. 切り替え自体を結果枠より前に出す（検索中）

    1 だけだと、一度検索を使ったあとにまた押せなくなる。結果が入ると
    `:empty` が外れるため。

    **これは見た目の検査では捕まらない。** 描画は正しく、状態も正しく、
    押したときだけ何も起きない。実際に押して確かめるしかない。
    """
    css = (repo_root() / "site" / "src" / "styles.css").read_text(encoding="utf-8")
    assert "#observablehq-search-results:empty" in css and "pointer-events: none" in css, (
        "空の検索結果枠の当たり判定を外していない"
    )
    import re as _re

    # **同じセレクタの塊が複数あることがある。** 最初の1つだけ見ると見落とす
    blocks = _re.findall(r"\.chrome-controls\s*\{(.*?)\}", css, _re.S)
    assert blocks, ".chrome-controls の定義が見つからない"
    assert any("z-index" in b for b in blocks), (
        ".chrome-controls が検索結果枠より前に出ていない（検索中に押せなくなる）"
    )


def test_the_sidebar_title_is_larger_than_the_page_links():
    """題字が下のページ名より小さいと、題字に見えない（iPhone で指摘された）。"""
    import re as _re

    css = (repo_root() / "site" / "src" / "styles.css").read_text(encoding="utf-8")
    title = _re.search(
        r"#observablehq-sidebar > ol:first-of-type > li\.observablehq-link > a\s*\{(.*?)\}",
        css,
        _re.S,
    )
    assert title, "題字の指定が無い"
    size = _re.search(r"font-size:\s*([\d.]+)px", title.group(1))
    assert size, "題字に font-size が無い"

    link = _re.search(r"#observablehq-sidebar a\s*\{(.*?)\}", css, _re.S)
    assert link, "一覧のリンクの指定が無い"
    base = _re.search(r"font-size:\s*([\d.]+)px", link.group(1))
    assert base, "一覧のリンクに font-size が無い"
    assert float(size.group(1)) > float(base.group(1)), (
        f"題字 {size.group(1)}px が一覧 {base.group(1)}px より大きくない"
    )


def test_the_default_colour_scheme_is_dark():
    """**既定はダーク。** 端末の設定が明るくても暗いまま出す（運営者の指示）。"""
    boot = (repo_root() / "site" / "src" / "theme-boot.js").read_text(encoding="utf-8")
    assert '"data-theme", saved === "light" ? "light" : "dark"' in boot, (
        "保存が無いときにダークを既定にしていない"
    )


def test_attribution_follows_the_populations_being_published():
    """**出典表記は公開する母集団に応じて出す。**

    `configs/publish.yaml` の一覧は国内の一次名簿を前提に書かれている。
    固定で出していると、米国の母集団を公開したときに SEC EDGAR と
    Wikidata が credit されない。出典表記は各提供元の規約に従う義務が
    あり（利用規約のページに明記している）、**落ちても画面上は何も
    起きないので気付けない。**
    """
    from mailauth.config import load_yaml
    from mailauth.p8_publish.runner import attribution_for

    cfg = load_yaml("configs/publish.yaml")

    jp = attribution_for({"jp-all-listed"}, cfg)
    assert any("EDINET" in a for a in jp), f"国内で EDINET が出ていない: {jp}"

    us = attribution_for({"us-all-listed"}, cfg)
    assert any("SEC" in a for a in us), f"米国で SEC EDGAR が出ていない: {us}"
    assert any("Wikidata" in a for a in us), f"米国で Wikidata が出ていない: {us}"

    # 両方公開すれば両方出る。重複はしない
    both = attribution_for({"jp-all-listed", "us-all-listed"}, cfg)
    assert any("EDINET" in a for a in both) and any("SEC" in a for a in both)
    assert len(both) == len(set(both)), f"出典が重複している: {both}"

    # **設定が無い母集団を黙って飛ばさない**
    unknown = attribution_for({"no-such-population"}, cfg)
    assert any("no-such-population" in a for a in unknown), (
        "設定が見つからない母集団を黙って飛ばしている"
    )

    # **P8 が実際にこれを使っていること。**
    # 仕組みだけ作って呼んでいないのが、このリポジトリで何度も起きた形。
    # 最初この検査は helper を直接叩くだけで、固定リストに戻しても素通りした
    import inspect

    from mailauth.p8_publish import runner as p8

    source = inspect.getsource(p8)
    assert "attribution_for(populations" in source, (
        "P8 が attribution_for を呼んでいない（固定リストのままになっている）"
    )
    assert 'manifest.attribution = list(cfg.get("attribution")' not in source, (
        "出典を固定リストから取っている"
    )


def test_the_site_does_not_claim_edinet_covers_every_population():
    """**EDINET は国内の名簿。** 米国の母集団には使っていない。

    「P1 は EDINET から確定する」と書いていたが、米国は SEC EDGAR である。
    業種も同じで、国内は EDINET の33業種、米国は SEC の SIC を写している。
    """
    for name in ("methodology.md", "sectors.md"):
        for sub in ("", "en/"):
            path = repo_root() / "site" / "src" / sub / name
            text = path.read_text(encoding="utf-8")
            if "EDINET" not in text:
                continue
            assert "SEC" in text, (
                f"{sub}{name} が EDINET だけに触れている。"
                "米国の母集団は SEC EDGAR なので、併記するか触れないこと"
            )


def test_tables_are_not_capped_at_the_prose_width():
    """**本文と表で必要な幅が違う。**

    Framework のテーマは `p, table, figure, h1…` をまとめて 640px で止める。
    本文はそれでよい ── 15px で 640px は1行65〜70字で、読むための幅として
    妥当である。**表は別で、640px に押し込めると列が折り返す。**

    実測（1440px の画面）では本文カラムが 1072px あり、**右に 432px 空けた
    まま「P3 メールドメイン確定」が2行になっていた。** 表は中身に合わせて
    伸ばす（`width: auto`）。`max-width: 100%` は本文カラムに対する 100% なので、
    狭い端末でも画面からはみ出さない。
    """
    import re as _re

    css = (repo_root() / "site" / "src" / "styles.css").read_text(encoding="utf-8")
    blocks = _re.findall(r"#observablehq-main table\s*\{(.*?)\}", css, _re.S)
    assert blocks, "#observablehq-main table の定義が見つからない"
    body = "\n".join(blocks)
    assert _re.search(r"max-width:\s*100%", body), (
        "表の上限を外していない。Framework の 640px が効いたままで、"
        "本文カラムに余白があるのに列が折り返す"
    )
    assert _re.search(r"width:\s*auto", body), (
        "表に width: auto が無い。Framework の width:100% が残ると、"
        "2列しかない表まで画面幅いっぱいに引き伸ばされる"
    )


def test_the_first_table_column_does_not_wrap_on_wide_screens():
    """1列目は見出しの役をしている（工程名・母集団名・列名）。

    **ここが折れるとどの行の話か読み取れなくなる。** 全ページの1列目は
    最長26文字（190px 程度）なので、広い画面では折らずに収まる。

    **狭い画面では戻すこと。** 折らないまま置くと表が画面より広くなり、
    横スクロールが出る。読みにくい折り返しの方がまだ扱える。
    """
    import re as _re

    css = (repo_root() / "site" / "src" / "styles.css").read_text(encoding="utf-8")
    nowrap = _re.search(
        r"#observablehq-main td:first-child\s*\{(.*?)\}", css, _re.S
    )
    assert nowrap and "nowrap" in nowrap.group(1), "1列目を折り返さない指定が無い"

    narrow = _re.search(r"@media \(max-width: 640px\)\s*\{(.*?)\n\}", css, _re.S)
    assert narrow, "狭い画面向けの指定が見つからない"
    assert _re.search(
        r"td:first-child[^{]*\{[^}]*white-space:\s*normal", narrow.group(1)
    ), (
        "狭い画面で折り返しを戻していない。表が画面より広くなり横スクロールが出る"
    )

    # 1列目が本当に 26 文字以内か。**長い見出しを足したらこの検査が教える**
    longest = ""
    for path in sorted((repo_root() / "site" / "src").glob("**/*.md")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.lstrip().startswith("|"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if not cells or set(cells[0]) <= set("-: "):
                continue
            if len(cells[0]) > len(longest):
                longest = cells[0]
    assert len(longest) <= 30, (
        f"表の1列目が {len(longest)} 文字ある（{longest!r}）。折り返さない指定を"
        "掛けているので、長すぎると表が広がりすぎる。短くするか指定を見直すこと"
    )


def test_bold_markers_actually_close_in_the_published_pages():
    """**書いた強調が、そのままアスタリスクとして表に出ていた。**

    方法論の表に `（**母集団ごとに名簿が違う。**下記）` と書いたものが、
    アスタリスクごと表示されていた。CommonMark では閉じ記号が
    right-flanking でなければ閉じと見なされず、**句読点の直後で、かつ
    直後が文字**だとその条件を満たさない（CommonMark 6.2
    left/right-flanking delimiter run）。

    つまり2つ目の `**` も「開き」としてしか働けず、対応する閉じが無いまま
    literal になる。**黙って通るので、書いた側は気付けない。**
    閉じ記号の直後には空白か区切りを置くこと（`**…違う** ── 下記`）。

    開きと閉じは位置で決まるので、**その場の文字だけでは判定できない。**
    CommonMark の規則で1つずつ分類して対応を取る。
    """
    import re as _re

    PUNCT = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
    PUNCT |= set("。、，．・：；！？「」『』（）【】〔〕〈〉《》…―‐−–—“”‘’")

    def _flanking(text: str, i: int, n: int) -> tuple[bool, bool]:
        """`text[i:i+n]` の `*` 連が開きになれるか・閉じになれるかを返す。"""
        before = text[i - 1] if i > 0 else " "
        after = text[i + n] if i + n < len(text) else " "
        b_ws, a_ws = before.isspace(), after.isspace()
        b_p, a_p = before in PUNCT, after in PUNCT
        left = not a_ws and (not a_p or b_ws or b_p)
        right = not b_ws and (not b_p or a_ws or a_p)
        return left, right

    def _unclosed(chunk: str) -> bool:
        """開いたまま閉じていない `**` があるか。"""
        # 行内コードの中は素通し。**規約どおり literal で出るのが正しい**
        chunk = _re.sub(r"`[^`]*`", lambda m: "x" * len(m.group(0)), chunk)
        depth = 0
        i = 0
        while i < len(chunk):
            if chunk[i] != "*":
                i += 1
                continue
            n = len(chunk[i:]) - len(chunk[i:].lstrip("*"))
            if n >= 2:
                left, right = _flanking(chunk, i, n)
                if depth and right:
                    depth -= 1
                elif left:
                    depth += 1
            i += n
        return depth > 0

    def _chunks(text: str):
        """強調が閉じるべき範囲ごとに切り出す。

        表の桝、段落の単位で見る。**段落をまたいで閉じることはできない**し、
        桝をまたいで対応させると、隣の桝の記号で相殺されて見逃す。
        """
        para: list[str] = []
        fenced = False
        for line in text.splitlines():
            if line.lstrip().startswith("```"):
                fenced = not fenced
                continue
            if fenced:
                continue  # コードブロックは markdown として解釈されない
            stripped = line.strip()
            if stripped.startswith("|"):
                if para:
                    yield " ".join(para)
                    para = []
                yield from stripped.strip("|").split("|")
            elif stripped:
                para.append(stripped)
            elif para:
                yield " ".join(para)
                para = []
        if para:
            yield " ".join(para)

    found = []
    for path in sorted((repo_root() / "site" / "src").glob("**/*.md")):
        for chunk in _chunks(path.read_text(encoding="utf-8")):
            if _unclosed(chunk):
                found.append(f"{path.name}: {chunk.strip()[:90]}")
    assert not found, (
        "強調の閉じ記号が閉じない位置にある。アスタリスクがそのまま公開される:\n  "
        + "\n  ".join(found)
    )


def test_percentage_axes_are_scaled_in_percent_units():
    """**`percent: true` は値を100倍する。`domain` は変換後の単位で読まれる。**

    `domain: [0, 1]` と併記していたため、0.905（90.5%）が 90.5 として
    [0,1] の軸に置かれ、**枠の90倍先**に描かれていた。症状は図によって違う。

      棒グラフ   全部の棒が枠の外まで伸び、**どれも同じ長さに見えた。**
                 DNSSEC（1.6%）と SPF（90.5%）の区別が付かない
      折れ線     線が枠の上に外れ、**何も描かれていないように見えた**

    **空の画面より悪い。** 棒グラフはもっともらしく見えて全部間違っている。
    データが1か月でも入らないと出ない不具合で、gold が空のうちは気付けない。
    """
    import re as _re

    for name in ("index.md", "en/index.md"):
        text = (repo_root() / "site" / "src" / name).read_text(encoding="utf-8")
        for scale in _re.findall(r"[xy]:\s*\{[^}]*percent:\s*true[^}]*\}", text):
            domain = _re.search(r"domain:\s*\[\s*0\s*,\s*([\d.]+)\s*\]", scale)
            assert domain, f"{name}: percent 軸に domain が無い → {scale}"
            assert domain.group(1) == "100", (
                f"{name}: percent: true の軸に domain: [0, {domain.group(1)}] を"
                "書いている。percent は値を100倍するので軸も 100 で取ること。"
                "**1 のままだと図形が枠の外に出る**"
            )


def test_the_time_series_does_not_colour_by_outcome():
    """時系列の3本は**入れ子**（SPF ⊃ DMARC ⊃ DMARC 強制）で、優劣ではない。

    Plot の既定は赤・青・橙。**このサイトは赤を「未対応」の意味で使っている**
    ので、一番達成している SPF が赤い線になり、凡例と意味が食い違う。
    合否の配色（--pass / --attention / --absent）も使えない ── 使うと
    「広い集合ほど合格」に見える。同じ色相の濃淡で包含を示す。

    **凡例の名前は、実際に描いている系列名と一致していなければならない。**
    ずれるとその系列だけ色が付かず、画面を見るまで分からない。
    """
    import re as _re

    for name in ("index.md", "en/index.md"):
        text = (repo_root() / "site" / "src" / name).read_text(encoding="utf-8")
        block = _re.search(r"color:\s*\{(.*?)\n\s*\},", text, _re.S)
        assert block, f"{name}: 時系列の color 指定が見つからない"
        body = block.group(1)

        colours = _re.findall(r'"(var\(--series-\d\)|#[0-9a-fA-F]{3,8})"', body)
        assert len(colours) == 3 and all(c.startswith("var(--series-") for c in colours), (
            f"{name}: 時系列の色を --series-* で指定していない（{colours}）。"
            "既定のままだと赤が「未対応」以外の意味で出る"
        )
        for band in ("--pass", "--attention", "--absent"):
            assert band not in body, (
                f"{name}: 時系列に合否の配色 {band} を使っている。"
                "3本は入れ子であって優劣ではない"
            )

        declared = _re.findall(r'domain:\s*\[([^\]]*)\]', body)
        assert declared, f"{name}: 凡例の domain が無い"
        names = [s.strip().strip('"') for s in declared[0].split(",")]
        plotted = _re.findall(r'(?:指標|Indicator):\s*"([^"]+)"', text)
        assert plotted, f"{name}: 描いている系列名が読み取れない"
        assert names == plotted, (
            f"{name}: 凡例 {names} と実際の系列 {plotted} が食い違う。"
            "**ずれた系列には色が付かない**"
        )


def _monthly_steps() -> list[dict]:
    import yaml

    text = (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(encoding="utf-8")
    return yaml.safe_load(text)["jobs"]["measure"]["steps"]


def test_the_expensive_lookups_survive_between_runs():
    """**高くついた結果を、時間切れで捨てない。**

    2026-09 の国内計測で、P1 は12分47秒かかった。その大半は gBizINFO を
    5 qps で 3,818社ぶん引く時間で、母集団そのものの取得は一瞬で終わっている。
    同じ月を流し直すたびに払い直すのは、相手の API にも失礼である。

    **月で区切る。** 企業の公式サイトは変わりうるので、月をまたいで使い回すと
    古い URL で固定され、**しかも数字は動かないので気付けない**（CT ログと
    同じ理屈）。月を跨ぐ復元はしない。

    **CT ログとは別の鍵で、別の場所を持ち越す。** `data/cache` をまとめて
    指すと、復元の順番によっては新しい CT のキャッシュに古いものを被せる。
    """
    steps = _monthly_steps()
    by_name = {s.get("name", ""): s for s in steps}

    restore = by_name.get("補完のキャッシュを復元")
    save = by_name.get("補完のキャッシュを保存")
    assert restore and save, "補完のキャッシュを持ち越していない（P1 が毎回12分かかる）"

    run_id = "${{ steps.run.outputs.id }}"
    for step in (restore, save):
        key = step["with"]["key"]
        assert run_id in key, f"鍵 {key!r} が月で区切られていない。古い URL で固定される"
    prefix = restore["with"]["restore-keys"].strip()
    assert run_id in prefix, (
        f"restore-keys {prefix!r} が月を跨いで当たる。先月の公式サイトを今月として使う"
    )

    # **時間切れでも残す。** 後続の工程で落ちても P1 の結果は失わない
    assert save.get("if") == "always()", "保存が成功時だけになっている"

    # 保存は P1 の直後（P2 より前）
    order = [s.get("name", "") for s in steps]
    assert order.index("補完のキャッシュを復元") < order.index("P1 母集団確定")
    assert order.index("P1 母集団確定") < order.index("補完のキャッシュを保存")
    assert order.index("補完のキャッシュを保存") < order.index("P2 ドメイン候補生成")

    # **CT ログの置き場と重ならないこと。** 重なると復元の順で上書きが起きる
    ct = {
        p.strip()
        for name in ("CT ログのキャッシュを復元", "CT ログのキャッシュを保存")
        for p in by_name[name]["with"]["path"].splitlines()
        if p.strip()
    }
    for step in (restore, save):
        paths = {p.strip() for p in step["with"]["path"].splitlines() if p.strip()}
        for a in paths:
            for b in ct:
                assert not (a == b or a.startswith(b + "/") or b.startswith(a + "/")), (
                    f"補完のキャッシュ {a!r} が CT ログの {b!r} と重なっている。"
                    "復元の順番によっては新しい方に古いものを被せる"
                )


def test_起点が取れなかった企業数を画面に出している():
    """**「企業 3,818 社」と大きく出して、測れたのが半分では誤読させる。**

    起点ドメインが取れなかった企業は候補が1件も無く、率の分母に入らない。
    数字の横に差を出さないと、読み手は total_entities 社を測ったと読む
    （原則5 が公開物で破れる）。日英の両方に要る。
    """
    for name in ("index.md", "en/index.md"):
        text = (repo_root() / "site" / "src" / name).read_text(encoding="utf-8")
        assert "entities_with_domains" in text, (
            f"{name}: 計測に現れた企業数を読んでいない"
        )
        assert "entityGap" in text, f"{name}: 差を出していない"
        # **差が無い月に「0社」と出さない。**注記が毎月出ると背景になる
        assert "entityGap > 0" in text, (
            f"{name}: 欠けが無い月にも注記を出している"
        )


def test_起点が取れなかった企業のことが方法論に書いてある():
    """画面の注記だけでは足りない。**限界は常時表示が要件**（法務）。"""
    ja = (repo_root() / "site" / "src" / "methodology.md").read_text(encoding="utf-8")
    en = (repo_root() / "site" / "src" / "en" / "methodology.md").read_text(encoding="utf-8")
    assert "## 起点ドメインが取れなかった企業" in ja
    assert "## Companies with no starting domain" in en
    for text, name in ((ja, "methodology.md"), (en, "en/methodology.md")):
        assert "分母" in text or "denominator" in text, f"{name}: 分母の話が無い"


def test_総括から方法論への案内が実在する見出しを指している():
    """**アンカーがずれても画面は壊れない。** 押しても何も起きないだけで、
    限界の説明に辿り着けなくなる。見出しを書き換えたときに気付けるようにする。
    """
    import re as _re

    pairs = (
        ("index.md", "methodology.md"),
        ("en/index.md", "en/methodology.md"),
    )
    for page, target in pairs:
        text = (repo_root() / "site" / "src" / page).read_text(encoding="utf-8")
        doc = (repo_root() / "site" / "src" / target).read_text(encoding="utf-8")
        anchors = _re.findall(r'href="\./methodology#([^"]+)"', text)
        assert anchors, f"{page}: 方法論への案内が無い"
        # Observable Framework の見出しアンカーは、記号を落として
        # 空白をハイフンにした小文字
        slugs = {
            _re.sub(r"[^\w\s-]", "", h).strip().lower().replace(" ", "-")
            for h in _re.findall(r"^##+\s+(.+)$", doc, _re.M)
        }
        for anchor in anchors:
            assert anchor.lower() in slugs, (
                f"{page}: #{anchor} に当たる見出しが {target} に無い（{sorted(slugs)}）"
            )


def test_工程の出力が時間切れを生き延びる():
    """**2026-09 の実行は P4 で殺され、P1〜P3 と bronze がすべて消えた。**

    残ったのは CT ログのキャッシュだけで、5時間ぶんの成果が無くなった。
    工程の出力そのものを持ち越さないと、何度流しても同じところで終わる。
    """
    steps = _monthly_steps()
    by_name = {s.get("name", ""): s for s in steps}
    run_id = "${{ steps.run.outputs.id }}"

    restore = by_name.get("工程の出力を復元")
    assert restore, "工程の出力を持ち越していない"
    assert restore["with"]["path"].strip() == f"data/runs/{run_id}"
    assert run_id in restore["with"]["key"], "鍵が月で区切られていない"
    pop = "${{ steps.run.outputs.pop }}"
    assert f"runs-{pop}-{run_id}-" in restore["with"]["restore-keys"], (
        "**月や母集団を跨いで復元している。** 別の月・別の母集団の出力が混ざる"
    )

    saves = [n for n in by_name if n.startswith("工程の出力を保存")]
    assert len(saves) >= 2, "P4 の前後で確保していない"
    keys = {by_name[n]["with"]["key"] for n in saves}
    assert len(keys) == len(saves), (
        "**保存の鍵が重なっている。** 同じ鍵には一度しか書けないので、"
        "2つ目が黙って捨てられる"
    )
    for name in saves:
        assert by_name[name].get("if") == "always()", (
            f"{name} が時間切れのときに走らない。**確保できないなら意味が無い**"
        )


def test_p4_の保存が_p4_の直後にある():
    """**一番高くつく工程の直後に確保する。** 後ろに置くと、そこへ辿り着く前に殺される。"""
    steps = _monthly_steps()
    names = [s.get("name", "") for s in steps]
    p4 = names.index("P4 DNS計測")
    save = names.index("工程の出力を保存（P4 まで）")
    assert save == p4 + 1, "P4 と保存の間に別の工程が挟まっている"

    p3 = names.index("P3 メールドメイン確定")
    save_p3 = names.index("工程の出力を保存（P3 まで）")
    assert p3 < save_p3 < p4, "P3 までの確保が P4 の前に無い"


def test_月次の_p4_は続きから測る():
    """**bronze は不変・追記のみ。** --resume 無しで流し直すと二重に測る。

    相手の DNS に無駄な負荷をかけ、件数の意味も壊れる。工程の出力を
    持ち越すようにした以上、ここが付いていないと前より悪くなる。
    """
    steps = _monthly_steps()
    p4 = next(s for s in steps if s.get("name") == "P4 DNS計測")
    assert "--resume" in p4["run"], (
        "P4 が続きから測らない。**持ち越した bronze に二重に書く**"
    )


def test_公開サイトを実際に押す検査が_ci_にある():
    """**要素があることと、指で押せることは別である。**

    iPhone で左下の切り替えが押せなかった不具合は、要素の存在・属性・
    CSS 変数を全部確認したうえで見逃した ── 押していなかったからである。
    文字列の検査は `z-index` を消せば落ちるが、**Observable Framework が
    構造を変えたら文字列は残ったまま挙動だけ壊れる。**
    """
    import yaml

    ci = (repo_root() / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    steps = yaml.safe_load(ci)["jobs"]["site"]["steps"]
    runs = "\n".join(str(s.get("run", "")) for s in steps)
    assert "check-browser.mjs" in runs, "CI が画面を押していない"
    assert "playwright install" in runs, "CI にブラウザが入っていない"

    names = [s.get("name", "") for s in steps]
    build = names.index("ビルド")
    check = names.index("画面の操作を確認")
    assert build < check, "ビルドより前に画面を確認しようとしている"

    script = repo_root() / "site" / "scripts" / "check-browser.mjs"
    assert script.is_file(), "検査の本体が無い"
    text = script.read_text(encoding="utf-8")
    # **本物の操作であること。** DOM を書き換えて「開いた」ことにすると、
    # 指で開けるかを確かめたことにならない
    assert "devices[\"iPhone 13\"]" in text, "電話の画面で確かめていない"
    assert "elementFromPoint" in text, "下敷きになっていないかを見ていない"
    assert ".tap(" in text, "押していない"


def test_切り替えの当たりが指の大きさを満たす():
    """WCAG 2.5.8 Target Size (Minimum) は 24x24 CSS px。

    11px の文字に padding 6px だと **23px で 1px 足りなかった**。
    押せたり押せなかったりする大きさなので、明示して確かめられる形にする。
    """
    css = (repo_root() / "site" / "src" / "styles.css").read_text(encoding="utf-8")
    block = css[css.index(".chrome-switch > * {") :]
    block = block[: block.index("}")]
    assert "min-height: 24px" in block, (
        "切り替えの当たりが 24px を下回りうる（WCAG 2.5.8）"
    )


def test_p1_の結果を実行の途中で読める():
    """**5時間半の工程の途中経過が、終わるまで読めなかった。**

    GitHub は実行中のジョブのログを返さない（404）。P1 のステップが終わって
    いても、分母がどれだけ埋まったかはジョブ全体が終わるまで分からない
    （2026-09 の見守りで実際に1時間以上待たされた）。

    成果物は実行中でも一覧・取得できる。**ステップ要約だけでは足りない**
    ── あちらはページを見る人には見えるが、API からは読めない。
    """
    steps = _monthly_steps()
    names = [s.get("name", "") for s in steps]

    p1 = names.index("P1 母集団確定")
    art = names.index("P1 の manifest を成果物にする")
    summary = names.index("P1 の結果を先に出す")
    assert p1 < summary < art, "P1 の直後に出していない"

    upload = steps[art]
    assert "upload-artifact" in upload["uses"], "成果物にしていない"
    assert upload.get("if") == "always()", (
        "**時間切れのときに走らない。** そのときこそ途中経過が要る"
    )
    assert "p1_population/_manifest.json" in upload["with"]["path"]
    # 工程が落ちても実行全体を落とさない（記録を出すのが目的）
    assert upload.get("continue-on-error") is True

    body = steps[summary]["run"]
    assert "GITHUB_STEP_SUMMARY" in body
    assert "wikidata_identity" in body, (
        "**この実行で一番知りたい数字**（起点がどれだけ埋まったか）が出ていない"
    )


# ===========================================================================
# 文書とコードのずれを、文字列ではなく突き合わせで捕まえる
#
# 「zdns が主力」と DESIGN.md が書いている間、既定は dnspython だった。
# **文書は誰も落とさないので、ずれたまま何か月も残る。**


def test_既定のバックエンドが文書と一致する():
    """DESIGN.md のバックエンド表が、実際の `--method` の既定と合うこと。"""
    import inspect
    import re

    from mailauth import cli

    src = inspect.getsource(cli.p4_measure)
    m = re.search(r'typer\.Option\("--method".*?\)\s*,?\s*\]\s*=\s*"(\w+)"', src, re.S)
    assert m, "--method の既定が読み取れない"
    default = m.group(1)

    design = (repo_root() / "DESIGN.md").read_text(encoding="utf-8")
    row = next(
        (ln for ln in design.splitlines() if ln.startswith(f"| `{default}` |")), None
    )
    assert row, f"DESIGN.md のバックエンド表に {default} の行が無い"
    assert "既定" in row, (
        f"**既定は {default} なのに、DESIGN.md がそう書いていない**: {row}"
    )
    # 既定でないものを「主力」と呼ばない
    for line in design.splitlines():
        if line.startswith("| `") and "**主力**" in line:
            assert f"| `{default}` |" in line, (
                f"既定でないバックエンドを主力と書いている: {line}"
            )


def test_ジョブの上限が文書と一致する():
    """運営者向けの文書が実際の打ち切り時間と合うこと。

    **5時間30分で切っているのに6時間と読ませると、見積りが30分ずれる。**
    """
    import yaml

    wf = yaml.safe_load(
        (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(encoding="utf-8")
    )
    minutes = wf["jobs"]["measure"]["timeout-minutes"]
    hours = minutes / 60
    text = (repo_root() / "OWNER-TASKS.md").read_text(encoding="utf-8")
    assert f"{int(hours)}時間{int(minutes % 60)}分" in text, (
        f"OWNER-TASKS.md が実際の打ち切り（{minutes}分）に触れていない"
    )


def test_csp_が実際の読み先を覆っている():
    """**CSP は、いま読んでいる先をそのまま書いたものである。**

    絞るためではなく、知らないうちに増えたら止まるようにするために置く。
    設定に外部の読み先を足して CSP を直し忘れると、公開してから画面が
    壊れる（配色も字も当たらない）。
    """
    import re

    headers = (repo_root() / "site" / "static" / "_headers").read_text(encoding="utf-8")
    csp = next(
        (
            ln.split(":", 1)[1].strip()
            for ln in headers.splitlines()
            if ln.startswith(" ") and ln.strip().startswith("Content-Security-Policy:")
        ),
        None,
    )
    assert csp, "CSP が無い"
    for directive in ("default-src", "style-src", "font-src", "script-src"):
        assert directive in csp, f"{directive} が無い"
    # 埋め込みを禁じる。公開サイトを別のページの枠に入れさせない
    assert "frame-ancestors 'none'" in csp

    config = (repo_root() / "site" / "observablehq.config.js").read_text(encoding="utf-8")
    origins = {
        f"https://{m}" for m in re.findall(r"https://([a-z0-9.-]+)", config)
    }
    for origin in origins:
        assert origin in csp, (
            f"**{origin} を読んでいるのに CSP が許していない。** "
            "公開すると画面が壊れる"
        )


def test_hsts_を出している():
    """**平文へ落とされる余地を残さない。**

    preload は付けない ── 一度載せると外すのに時間がかかるので、
    載せる判断は運営者がする。
    """
    headers = (repo_root() / "site" / "static" / "_headers").read_text(encoding="utf-8")
    # **注記の行を拾わない。** ヘッダは字下げされた行にだけ書いてある
    line = next(
        (
            ln
            for ln in headers.splitlines()
            if ln.startswith(" ") and "Strict-Transport-Security" in ln
        ),
        None,
    )
    assert line, "HSTS が無い"
    assert "max-age=" in line and "includeSubDomains" in line
    assert "preload" not in line, "preload は運営者が判断する"


def test_ブラウザ検査が本番のヘッダを付けている():
    """**CSP を文字列で書いただけでは、効くかどうか分からない。**"""
    script = (repo_root() / "site" / "scripts" / "check-browser.mjs").read_text(
        encoding="utf-8"
    )
    assert "_headers" in script, "本番のヘッダを読んでいない"
    assert "Content Security Policy" in script or "Refused to" in script, (
        "CSP 違反を拾っていない（違反はコンソールにしか出ない）"
    )


def test_workflowのsteps参照は実在するidだけを指す():
    """**`steps.<id>.outputs` は id が無くても空文字で通る。**

    誤記や id の付け忘れは失敗せず、**その行が黙って空になる**だけである。
    復元できたキャッシュの鍵を成果物に書き出す仕組みは、まさにこの形で
    壊れると「何も復元できなかった」ように見える ── 区別が付かない（原則5）。

    ワークフロー全体を見て、参照されている id が実在することを確かめる。
    """
    import re as _re

    for name in ("monthly.yml", "ci.yml", "deploy.yml"):
        path = repo_root() / ".github" / "workflows" / name
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        declared = set(_re.findall(r"^\s*id:\s*([A-Za-z0-9_-]+)\s*$", text, _re.M))
        referenced = set(_re.findall(r"steps\.([A-Za-z0-9_-]+)\.outputs", text))
        missing = referenced - declared
        assert not missing, f"{name}: 実在しない step id を参照している: {sorted(missing)}"


def test_復元できたものが実行中に読める():
    """**5時間の実行が「何を持って始めたか」を、終わるまで読めないのは困る。**

    P2 の所要はほぼ CT キャッシュの件数で決まるのに、復元の成否はログに
    しか出ず、実行中のログは GitHub が返さない（404）。成果物は実行中でも
    取れるので、そちらに出す。
    """
    text = (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(
        encoding="utf-8"
    )
    assert "upload-artifact" in text
    # 成果物として上がっていること。**ステップ要約だけでは API から読めない**
    block = text[text.index("復元できたものを先に出す") :]
    block = block[: block.index("P1 母集団確定")]
    assert "ct_entries" in block, "CT キャッシュの件数を出していない"
    assert "uses: actions/upload-artifact" in block, (
        "要約に書いているだけで成果物になっていない（API から読めない）"
    )


def test_時間切れの続きは_P4_から流せる():
    """**流し直すたびに P1〜P3 をやり直すと、また同じ所で切れる。**

    2026-10 の米国計測は P4 の途中で時間切れになった。P1〜P3 だけで
    3時間15分あり、流し直しても P4 に残るのは2時間ほどだった。

    続きから流すときは P1〜P3 を飛ばす。**ただし、飛ばしてよいのは
    その出力が復元できたときだけ** ── 復元できていないのに飛ばすと、
    P4 が「入力が無い」で落ちて理由が読み取りにくい。確認は
    continue-on-error にしない（ここで止まるのが目的）。
    """
    import yaml

    workflow = yaml.safe_load(
        (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(encoding="utf-8")
    )
    # yaml は `on` を真偽値として読む
    inputs = (workflow.get("on") or workflow.get(True))["workflow_dispatch"]["inputs"]
    assert inputs["start_from"]["default"] == "p1", "既定は最初から流すこと"
    assert "p4" in inputs["start_from"]["options"]

    steps = workflow["jobs"]["measure"]["steps"]
    by_name = {s.get("name"): s for s in steps}
    for name in ("P1 母集団確定", "P2 ドメイン候補生成", "P3 メールドメイン確定"):
        assert "start_from != 'p4'" in str(by_name[name].get("if", "")), (
            f"{name} が start_from=p4 でも走る"
        )
    for name in ("P4 DNS計測", "P5 パース", "P7 集計"):
        assert "start_from" not in str(by_name[name].get("if", "")), f"{name} まで飛ばしている"

    check = by_name["続きから流せるか確かめる"]
    assert "start_from == 'p4'" in str(check.get("if", ""))
    assert not check.get("continue-on-error"), "確認が落ちても先に進んでしまう"
    for phase in ("p1_population", "p2_candidates", "p3_domains"):
        assert phase in check["run"], f"{phase} の出力があるかを見ていない"
    names = [s.get("name") for s in steps]
    assert names.index("工程の出力を復元") < names.index("続きから流せるか確かめる") < names.index(
        "P1 母集団確定"
    ), "復元のあと、P1 の前に確かめること"


def test_P4_はジョブの上限より先に自分で止まる():
    """**外から殺されると P4 の manifest が残らない。**

    2026-10 の米国計測は P4 の途中でジョブの上限に当たり、時間切れや投げ直しが
    どれだけあったかを確かめられなかった。上限の値を2か所に書くので、
    ずれたら（上限だけ延ばした等）ここで止める。

    止まった月の gold は分母が揃っていない。**公開データセットに入れない。**
    """
    import yaml

    text = (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    job = workflow["jobs"]["measure"]
    by_name = {s.get("name"): s for s in job["steps"]}

    p4 = by_name["P4 DNS計測"]
    assert "--max-minutes" in p4["run"], "P4 に持ち時間を渡していない"
    assert "--resume" in p4["run"], "続きから測っていない"
    assert int(p4["env"]["JOB_TIMEOUT_MINUTES"]) == int(job["timeout-minutes"]), (
        "P4 の持ち時間の計算が、ジョブの上限とずれている"
    )
    assert int(p4["env"]["RESERVE_MINUTES"]) >= 20, "後ろの工程に残す時間が短すぎる"
    assert "JOB_STARTED" in by_name["run_id を決める"]["run"], "経過時間の起点が無い"

    commit = by_name["gold と実行記録をコミット"]["run"]
    assert "STOPPED_AT_TIME_BUDGET" in commit, (
        "P4 が途中で止まった月の gold を、公開データセットに入れてしまう"
    )
    gate = commit[commit.index("STOPPED_AT_TIME_BUDGET") :]
    assert gate.index("p4_incomplete") < gate.index("git add gold"), (
        "止まったかどうかを見る前に gold を add している"
    )


def test_前の月より小さい劣化した月は公開せず_変更履歴にも載せない():
    """**crt.sh が落ちていて前の月より分母が小さい月は公開しない**（運営者の判断、
    2026-10-31。BACKLOG 10）。

    公開しない月は変更履歴にも載せない。変更履歴は手元の gold から作るので、
    2026-10 の米国計測を publish=no で回したとき「2026-10」が載っていた。
    """
    import yaml

    workflow = yaml.safe_load(
        (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(encoding="utf-8")
    )
    by_name = {s.get("name"): s for s in workflow["jobs"]["measure"]["steps"]}
    commit = by_name["gold と実行記録をコミット"]["run"]

    assert "GOLD_BELOW_PREVIOUS_MONTH" in commit, "P7 の印を読んでいない"
    assert commit.index("below_previous=1") < commit.index("git add gold"), (
        "印を見る前に gold を add している"
    )
    assert '|| [ -n "$below_previous" ]' in commit, "公開しない条件に入っていない"
    assert '|| [ -n "$p7_refused" ]; then' in commit, "P7 が止まった月を公開する扱いにしている"
    # 公開しない側の分岐では、変更履歴を add しない（作り直した分を捨てる）
    branch = commit[commit.index('|| [ -n "$p7_refused" ]; then') : commit.index("else\n")]
    assert "changelog.md" not in branch.split("git checkout --")[0], (
        "公開しない月を変更履歴に載せてしまう"
    )
    assert "git checkout -- site/src/changelog.md site/src/en/changelog.md" in branch


def test_実行報告と作業リストは母集団ごとの名前にする():
    """**同じ月に国内と米国の両方を測る。** 月だけの名前だと後の方が上書きする。

    2026-11 は国内を 11-01 に、米国を 11-02 に測る。
    """
    by_name = {s.get("name"): s for s in _monthly_steps()}
    report = by_name["工程レポート"]["run"]
    assert '--out "runs/${{ steps.run.outputs.id }}-${{ steps.run.outputs.pop }}.md"' in report
    worklist = by_name["未知 MX ホストの作業リスト"]["run"]
    assert "${{ steps.run.outputs.pop }}-worklist.md" in worklist


def test_公開しない実行の報告で公開済みの報告を上書きしない():
    """2026-11-01 の国内の流し直しで、P7 が gold を書かずに止まったのに、
    その実行の報告が runs/2026-11.md を上書きした。**runs/<月>-<母集団>.md は
    公開した gold の記録である。**
    """
    by_name = {s.get("name"): s for s in _monthly_steps()}
    commit = by_name["gold と実行記録をコミット"]["run"]
    assert """jq -r '.status' "$P7M")" = "failed" ]""" in commit, "P7 の失敗を見ていない"
    branch = commit[commit.index('|| [ -n "$p7_refused" ]; then') : commit.index("else\n")]
    assert 'git cat-file -e "HEAD:$REPORT"' in branch
    assert "runs/attempts/" in branch
    assert branch.index('mv "$REPORT"') < branch.index('git checkout -- "$REPORT"')


def test_runs_に月だけの名前の報告が残っていない():
    """名前を母集団ごとにした（2026-11-01）。古い名前のファイルを残すと、
    どの母集団の記録か分からないものが並ぶ。
    """
    import re

    names = [p.name for p in (repo_root() / "runs").glob("*.md")]
    bad = [n for n in names if re.fullmatch(r"\d{4}-\d{2}(-worklist)?\.md", n)]
    assert not bad, f"母集団の無い名前: {bad}"


def test_工程の出力のキャッシュは母集団と月で分ける():
    """**月だけで区切ると、同じ月の別の母集団の出力が復元される。**

    2026-10 に米国を回したあと国内を同じ月で回すと、米国の P1〜P4 の出力が
    戻り、P4 は米国の bronze を「測り終えた」と読み、P5 は米国のドメインまで
    読む。
    """
    text = (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(encoding="utf-8")
    keys = [
        line.strip()
        for step in _monthly_steps()
        for field in ("key", "restore-keys")
        for line in str((step.get("with") or {}).get(field, "")).splitlines()
        if line.strip().startswith("runs-")
    ]
    assert len(keys) >= 4, f"工程の出力のキャッシュが見つからない: {keys}"
    for key in keys:
        assert key.startswith("runs-${{ steps.run.outputs.pop }}-${{ steps.run.outputs.id }}-"), (
            f"母集団で分けていない: {key}"
        )
    assert "pop=" in text, "母集団の名前を出力していない"


def test_変更履歴の書き出し先が全部コミットされる():
    """**片方の言語だけ進むと、両言語が違うことを言う。**

    `mailauth changelog` は日本語版と英語版の両方を書く。ワークフローが
    片方しか `git add` していないと、

      1. 公開サイトの英語版が**永久に更新されない**
      2. 追跡済みファイルが未ステージで残り、**push のやり直しが動かない**
         （`cannot pull with rebase: You have unstaged changes.`）

    2026-09 の run 11 で実際に両方起きた。全工程が通ったあと、最後の
    push だけが落ちて成果が消えている。

    **文字列を書き写すのではなく、実装から書き出し先を取って突き合わせる。**
    出力先が増えたら、ワークフローを直すまでここが落ちる。
    """
    import inspect
    import re as _re

    from mailauth import cli

    src = inspect.getsource(cli.changelog_cmd)
    # `config_path("site/...")` で組み立てている書き出し先
    targets = set(_re.findall(r'config_path\(\s*"(site/[^"]+)"\s*\)', src))
    assert targets, "changelog の書き出し先が読み取れない（実装が変わった？）"

    workflow = (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(
        encoding="utf-8"
    )
    adds = [ln for ln in workflow.splitlines() if "git add" in ln]
    assert adds, "monthly.yml に git add が無い"

    for t in sorted(targets):
        assert any(t in ln for ln in adds), (
            f"changelog が書く {t} が monthly.yml の git add に無い。"
            "公開サイトの片方の言語が更新されないまま残る"
        )


def test_pushのやり直しが未ステージの変更で止まらない():
    """**やり直しの仕組みが、やり直せない形になっていた。**

    追跡済みファイルに未ステージの変更が1つでもあると `git pull --rebase`
    は止まる。計測は何時間もかかるので、その間に main が動くのは普通に
    起きる ── **やり直しが効かないと、そのたびに成果を失う。**
    """
    workflow = (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(
        encoding="utf-8"
    )
    pulls = [ln for ln in workflow.splitlines() if "git pull --rebase" in ln]
    assert pulls, "push のやり直しが無い"
    for ln in pulls:
        assert "--autostash" in ln, (
            f"未ステージの変更があると止まる: {ln.strip()}"
        )


def test_公開しない実行でも数字が読める():
    """**「出す前に見て決める」には、見る手段が要る。**

    2026-09-25 に「全件だが公開しない」形で2回回したが、どちらも数字が
    見られないまま終わった ── gold はコミットされず、ランナーごと消える。
    見る手段が無いまま「見てから決める」と言っていた。

    成果物は実行中でも取れるし、公開とは無関係に残る。
    """
    text = (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(
        encoding="utf-8"
    )
    assert "gold を成果物にする" in text, "gold を成果物にしていない"
    block = text[text.index("gold を成果物にする") :]
    block = block[: block.index("R2 に退避")]
    assert "upload-artifact" in block
    assert "gold/month=" in block, "gold そのものを上げていない"
    # **parquet だけでは手元で開く道具が要る。** サイト用の JSON も一緒に
    assert "site/src/data" in block, "読める形（JSON / CSV）が入っていない"
    assert "if: always()" in block, (
        "後段が落ちると数字が取れない。gold が書けた時点で残すこと"
    )


def test_公開しない意図を名前で言える():
    """**意図は副作用で表さない。**

    以前は「limit を入れると gold をコミットしない」しか無く、全件を公開
    せずに回すには limit に大きい値を入れて副作用を使うことになっていた。
    **limit は「その数字が母集団を代表していない」という別の意味**なので、
    読み手は何が起きたのか分からない。
    """
    text = (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(
        encoding="utf-8"
    )
    inputs = text[text.index("workflow_dispatch:") : text.index("concurrency:")]
    assert "publish:" in inputs, "公開するかどうかの入力が無い"
    assert 'default: "yes"' in inputs, (
        "既定が公開でないと、月次の自動実行が黙って公開しなくなる"
    )
    # 2つの理由が両方とも gold を止めること
    commit = text[text.index("gold と実行記録をコミット") :]
    assert "inputs.publish" in commit, "publish の指定がコミット段で読まれていない"


def test_月次の結果が自動で公開される():
    """**既定のトークンで作られた push は、他のワークフローを起動しない。**

    `deploy.yml` には長らく「月次ワークフローのコミットが引き金になる」と
    書いてあったが、そうならない（GitHub の無限ループ防止）。

    2026-09-28、初めて gold がコミットされた日に実際に起きた ── その
    コミットに対する実行は0件で、手で起こすまで公開されなかった。
    **八工程が一度も最後まで通っていなかったので、誰も踏んでいなかった。**

    **名前を書き写さない。** 月次側の `name:` を読んで突き合わせる ──
    あちらを改名したら、ここが黙って効かなくなるのを捕まえる。
    """
    import re as _re

    wf = repo_root() / ".github" / "workflows"
    monthly = wf / "monthly.yml"
    deploy = wf / "deploy.yml"
    m = _re.search(r"^name:\s*(.+?)\s*$", monthly.read_text(encoding="utf-8"), _re.M)
    assert m, "monthly.yml に name が無い"
    monthly_name = m.group(1).strip().strip("\"'")

    text = deploy.read_text(encoding="utf-8")
    assert "workflow_run:" in text, (
        "月次の完了で公開が起きない。bot の push では push イベントが飛ばない"
    )
    block = text[text.index("workflow_run:") :]
    block = block[: block.index("workflow_dispatch:")]
    assert monthly_name in block, (
        f"workflow_run が参照している名前が monthly.yml の name（{monthly_name}）と違う"
    )


def test_自動で頼まれた月次はデプロイを自分で頼む():
    """**既定のトークンで頼まれた実行の完了は、workflow_run を飛ばさない。**

    CT の補充が積み残し 2% 未満で頼む月次の流し直しは github-actions[bot]
    が起こす。その完了では deploy.yml が起動しない ── 2026-11-04 の米国の
    流し直し（run 41767593532）は gold を公開したのにサイトに出なかった。

    workflow_dispatch は既定のトークンでも起動できるので、月次の側から
    頼む。人が起こした実行は workflow_run で公開されるので、二重に頼まない。
    """
    text = (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(
        encoding="utf-8"
    )
    assert "- name: 公開サイトのデプロイを頼む" in text, "月次の側からデプロイを頼んでいない"
    step = text[text.index("- name: 公開サイトのデプロイを頼む") :]
    step = step[: step.index("- name:", 10)]
    assert "github.triggering_actor == 'github-actions[bot]'" in step, (
        "人が起こした実行でも頼んでいる（workflow_run と二重になる）"
    )
    assert "success()" in step, "落ちた実行のあとにも公開してしまう"
    assert "gh workflow run deploy.yml" in step
    # **コミットより後に頼む**（先に頼むと前の gold を出す）
    assert text.index("gold と実行記録をコミット") < text.index(
        "- name: 公開サイトのデプロイを頼む"
    )


def test_月初の自動実行は続けて米国を頼む():
    """**schedule は入力を持てないので、既定の母集団（国内）しか回らない。**

    2026-11 の米国は手で起こしていた。頼み忘れると、その月の米国が抜ける。
    同時に流すと crt.sh から見た本数が倍になるので、国内の後に頼む。
    """
    text = (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(
        encoding="utf-8"
    )
    assert "- name: 米国の計測を頼む" in text, "月初の自動実行が米国を頼んでいない"
    step = text[text.index("- name: 米国の計測を頼む") :]
    step = step[: step.index("- name:", 10)]
    assert "github.event_name == 'schedule'" in step, (
        "手で起こした実行でも米国を頼んでしまう（米国の実行が米国を頼み続ける）"
    )
    assert "always()" in step, "国内が落ちると米国まで止まる"
    assert "population=configs/populations/us-all-listed.yaml" in step
    assert 'run_id="${{ steps.run.outputs.id }}"' in step, "別の月を測ってしまう"
    # 補充より先に頼む（補充は月次計測の走っている間は何もしない）
    assert text.index("- name: 米国の計測を頼む") < text.index("- name: CT の補充を頼む")


def test_月初に頼まれた米国の後にグループ会社を頼む():
    """BACKLOG 52。国内 → 米国 → グループ会社の順。手で起こした実行からは頼まない。"""
    text = (repo_root() / ".github" / "workflows" / "monthly.yml").read_text(
        encoding="utf-8"
    )
    step = text[text.index("- name: グループ会社の計測を頼む") :]
    step = step[: step.index("- name:", 10)]
    assert "github.triggering_actor == 'github-actions[bot]'" in step
    assert "us-all-listed.yaml" in step
    assert "population=configs/populations/jp-all-listed-group.yaml" in step
    assert 'run_id="${{ steps.run.outputs.id }}"' in step


def test_グループ会社のgoldがもうある月は米国の後にグループ会社を頼まない():
    """見張り役が米国を頼み直すたびに、公開済みのグループ会社も測り直していた
    （2026-12-03〜04 に3回）。その間は補充が止まる。"""
    text = (repo_root() / ".github/workflows/monthly.yml").read_text(encoding="utf-8")
    step = text[text.index("- name: グループ会社の計測を頼む") :]
    step = step[: step.index("- name:", 10)]
    check = step.index("'jp-all-listed-group' in t.column('population_id')")
    assert 'gold/month=${{ steps.run.outputs.id }}/stats_overall.parquet' in step
    assert check < step.index("gh workflow run monthly.yml")
    assert "exit 0" in step[check : step.index("gh workflow run monthly.yml")]


def test_資格情報つきの確認も配り終わるまで待つ():
    """**認証なしの 401 は関数が返すので、中身より先に返る。**

    資格情報つきでは静的な中身まで届くので、配り終わるまで 404 が返る。
    1回で判定して、出したもの自体は正しいのにデプロイが赤くなった
    （2026-11-04、国内 2026-11 の公開）。
    """
    deploy = (repo_root() / ".github" / "workflows" / "deploy.yml").read_text(
        encoding="utf-8"
    )
    auth = deploy[deploy.index('-u "$BASIC_USER:$BASIC_PASS"') - 400 :]
    auth = auth[: auth.index("正しい資格情報: 200")]
    assert "for _ in $(seq" in auth, "資格情報つきの確認が1回きり"
    assert "404|000) sleep" in auth, "404 を待たずに落としている"


def test_失敗した月次の結果を公開しない():
    """**workflow_run は成否にかかわらず飛んでくる。**

    打ち切られた実行や落ちた実行のあとに公開が走ると、途中までの
    データがサイトに出る。
    """
    text = (repo_root() / ".github" / "workflows" / "deploy.yml").read_text(
        encoding="utf-8"
    )
    job = text[text.index("jobs:") :]
    assert "workflow_run.conclusion == 'success'" in job, (
        "月次が失敗しても公開してしまう"
    )
    # **他の引き金（人の push・手動）まで止めない**
    assert "github.event_name != 'workflow_run'" in job, (
        "人の push や手動実行まで止まっている"
    )


def test_basic_auth_is_enforced_and_never_hardcoded():
    """公開サイトの Basic 認証（運営者の依頼、2026-09-29）。

    **このリポジトリは公開されている。** 利用者名とパスワードをソースに
    書くと、認証をかけた意味がそのまま無くなる。

    **設定が無いときは閉じる。** 素通しにすると、設定し忘れた状態が
    「認証がかかっているつもりのまま公開されている」状態になり、
    気付く手段が無い。
    """
    mw = repo_root() / "functions" / "_middleware.js"
    assert mw.is_file(), "Basic 認証の middleware が無い"
    src = mw.read_text(encoding="utf-8")

    assert "env.BASIC_AUTH_USER" in src and "env.BASIC_AUTH_PASS" in src, (
        "資格情報を環境変数から読んでいない"
    )
    assert "if (!user || !pass) return unauthorized();" in src, (
        "設定が無いときに閉じる分岐が無い。素通しになる"
    )
    assert "401" in src and "WWW-Authenticate" in src, "401 を返していない"

    # **値を書かない。** 依頼された値がそのまま入っていないこと
    body = src.replace("BASIC_AUTH_USER", "").replace("BASIC_AUTH_PASS", "")
    for literal in ('"mki"', "'mki'", "bWtpOm1raQ=="):
        assert literal not in body, f"資格情報がソースに書かれている: {literal}"

    deploy = (repo_root() / ".github" / "workflows" / "deploy.yml").read_text(
        encoding="utf-8"
    )
    assert "secrets.BASIC_AUTH_USER" in deploy and "secrets.BASIC_AUTH_PASS" in deploy, (
        "GitHub secrets から流し込んでいない"
    )
    # **出した後に確かめる。** `functions/` が拾われなければ認証は効かないが、
    # デプロイ自体は成功してしまう
    assert "認証なしで $code が返った" in deploy, (
        "デプロイ後に 401 を確かめる段が無い。"
        "かけたつもりで素通しになっていても気付けない"
    )
    assert '-u "$BASIC_USER:$BASIC_PASS"' in deploy, (
        "正しい資格情報で通ることを確かめていない。"
        "401 だけ見ていると、誰も入れない状態を成功と読む"
    )
    # **middleware を直しても出ないと、掛かっていない状態が黙って続く**
    assert '- "functions/**"' in deploy, (
        "functions/ がデプロイの引き金に入っていない。"
        "認証の中身を直しても公開に反映されない"
    )


def test_pages_that_show_one_population_filter_by_it():
    """**国と国を同じ表に混ぜない。**

    gold は月ごとに複数の母集団を持つ（`_merge_other_populations`）。
    月だけで絞ると国内と海外が1つの表に並び、**同じベンダーが2行に出て、
    分母の違う行が隣り合う。**

    母集団が1つのうちは見た目で気付けない ── 米国を入れる直前に
    気付いた。だから画面ではなく原稿の側で縛る。
    """
    for name in (
        "platforms.md",
        "sectors.md",
        "en/platforms.md",
        "en/sectors.md",
    ):
        path = repo_root() / "site" / "src" / name
        text = path.read_text(encoding="utf-8")
        assert "population_id === population" in text, (
            f"{name} が母集団で絞っていない。月だけで絞ると国が混ざる"
        )
        assert "Inputs.select(populations" in text, (
            f"{name} に母集団の選択が無い。絞っても選べなければ片方しか見えない"
        )


def test_ワークフローは_pipefail_付きの_bash_で走る():
    """**`shell:` を書かないと、Actions は `bash -e {0}` で走らせる。**

    `pipefail` が付かないので、`cmd | tee` の cmd が失敗してもステップは
    成功になる。2026-10-18、crt.sh の DB 直結の試験が、接続を断られた
    （`max_client_conn`）のに success で終わった。`shell: bash` と書けば
    `bash --noprofile --norc -eo pipefail {0}` になる。

    ジョブ側の `defaults.run` があると上書きされうるので、そちらにも要る。
    """
    import re as _re

    import yaml

    for path in sorted((repo_root() / ".github" / "workflows").glob("*.yml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        top = ((data.get("defaults") or {}).get("run") or {}).get("shell")
        assert top == "bash", f"{path.name}: 先頭に defaults.run.shell: bash が無い"
        for job_name, job in (data.get("jobs") or {}).items():
            run = (job.get("defaults") or {}).get("run")
            if run is not None:
                assert run.get("shell") == "bash", (
                    f"{path.name}:{job_name}: ジョブの defaults.run に shell: bash が無い"
                )
            for step in job.get("steps") or []:
                shell = step.get("shell")
                assert shell in (None, "bash") or _re.search(r"pipefail", str(shell)), (
                    f"{path.name}:{job_name}: ステップ {step.get('name')} が別の shell を使っている"
                )



def test_previous_month_silver_survives_between_runs():
    """**前月比が出るように、前の月の silver を持ち越す。**

    2026-11 まで一度も前月比が出ていなかった（NO_PREVIOUS_FACTS /
    NO_PREVIOUS_RUN / NO_STALE_HISTORY）。月次計測は毎回別のランナーで走り、
    Actions のキャッシュは7日で消える。成果物（90日）に残して、翌月に取る。
    """
    steps = _monthly_steps()
    names = [s.get("name", "") for s in steps]
    fetch = names.index("前の月の silver を取ってくる")
    # 復元の前に取る（取り方が工程の出力の復元とぶつからない）
    assert fetch < names.index("工程の出力を復元")
    run = steps[fetch]["run"]
    assert "silver-${{ steps.run.outputs.pop }}-$PREV" in run
    assert "for BACK in 1 2" in run  # P7 は前々月の facts も読む
    assert "expired" in run  # 期限切れの成果物を拾わない
    assert steps[fetch].get("continue-on-error") is True

    upload = steps[names.index("silver を成果物にする")]
    assert upload["with"]["name"] == (
        "silver-${{ steps.run.outputs.pop }}-${{ steps.run.outputs.id }}"
    )
    assert upload["with"]["retention-days"] >= 60
    paths = upload["with"]["path"]
    for part in ("entities.parquet", "facts.parquet", "inferences.parquet"):
        assert part in paths
    # 決める段を通ったときだけ上げる
    assert "steps.silver.outputs.keep == '1'" in upload["if"]
    gate = steps[names.index("silver を残すか決める")]["run"]
    # 動作確認・時間切れ・P6 まで届かない実行の silver で、揃った月を押しのけない
    assert "github.event.inputs.limit" in gate
    assert "STOPPED_AT_TIME_BUDGET" in gate
    assert "inferences.parquet" in gate
    # **P2 が途中でやめた実行・P7 が gold を作らなかった実行も残さない**
    # （2026-11-02 の国内の流し直しで 430 ドメインぶんの silver が残った）
    assert "PHASE_BUDGET_EXCEEDED" in gate
    assert "CANDIDATE_LIMIT_REACHED" in gate
    assert "p7_aggregate/_manifest.json" in gate
    # 取る側でも確かめる。P7 の manifest を一緒に上げ、失敗した実行のものは使わない
    assert "p7_aggregate/_manifest.json" in paths
    assert "p7_aggregate/_manifest.json" in run and '"failed"' in run


def test_push_が落ちたら最新の_main_の上で_gold_を作り直す():
    """**同じ月の gold は母集団をまたいで1つのファイル**（parquet、バイナリ）。

    2026-11-02、国内の流し直しが gold をコミットした直後に、その前の main から
    始まった米国の実行が push で落ち、rebase は parquet を合わせられずに3回とも
    失敗した。公開するはずの米国の gold が消えた。
    """
    steps = _monthly_steps()
    run = next(s for s in steps if s.get("name") == "gold と実行記録をコミット")["run"]
    loop = run[run.index('for attempt in 1 2 3; do') :]
    # 公開する実行では rebase せず、最新の main に揃えてから P7 を作り直す
    assert 'git reset --hard "origin/$branch"' in loop
    reset_at = loop.index('git reset --hard "origin/$branch"')
    p7_at = loop.index("mailauth p7-aggregate")
    assert reset_at < p7_at, "揃える前に作り直しても、また同じところで落ちる"
    # 変更履歴・訂正履歴も作り直す（gold から作るので）
    assert "mailauth changelog" in loop[p7_at:]
    # この母集団の報告は退避した分を戻す。他の母集団の報告は main のものを残す
    assert 'cp "$SAVED/report.md" "$REPORT"' in loop
    assert "cp -a" not in loop, "runs/ を丸ごと戻すと、他の母集団の新しい報告を古いもので上書きする"
    # 作りかけの rebase を残さない
    assert "git rebase --abort" in loop


def test_個社別明細をサイトに置くなら_サイト全体の_Basic_認証と_401_の確認が揃っている():
    """publish.yaml の private_drilldown（運営者の判断、2026-11-06）。

    **個社名付きの明細は、認証の内側にしか置かない。** 置くのはデプロイの
    ときで、リポジトリには入れない（公開リポジトリなので入れた時点で外に出る）。
    """
    import yaml as _yaml

    cfg = _yaml.safe_load((repo_root() / "configs" / "publish.yaml").read_text(encoding="utf-8"))
    drill = cfg.get("private_drilldown") or {}
    if not drill.get("enabled"):
        return
    middleware = (repo_root() / "functions" / "_middleware.js").read_text(encoding="utf-8")
    assert "BASIC_AUTH_USER" in middleware and "unauthorized()" in middleware, (
        "サイト全体の Basic 認証（functions/_middleware.js）が無いのに個社別明細を置こうとしている"
    )
    deploy = (repo_root() / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    assert "steps.drill.outputs.placed" in deploy and "認証の外に出ている" in deploy, (
        "個社別明細を置いたあとに、認証なしで 401 が返ることを確かめていない"
    )
    # リポジトリ（公開）の中に明細を置かない
    site = repo_root() / "site" / "src" / str(drill.get("path") or "companies")
    assert not site.exists(), f"{site} がリポジトリにある。明細は公開リポジトリに入れない"


def test_houjin_bangou_webapi_notice_is_always_published():
    """法人番号 Web-API 利用規約 第6条の一文が、どの母集団を公開しても出ること。

    アプリケーション ID を置いた時点で API を使い始める。第6条は「本機能を利用した
    サービスを提供する場合は」この一文を明示するよう求めており、文言は変えられない。
    """
    from mailauth.config import load_yaml
    from mailauth.p8_publish.runner import attribution_for

    notice = (
        "このサービスは、国税庁法人番号システムWeb-API 機能を利用して取得した情報をもとに"
        "作成しているが、サービスの内容は国税庁によって保証されたものではない"
    )
    cfg = load_yaml("configs/publish.yaml")
    for pops in ({"jp-all-listed"}, {"us-all-listed"}, {"jp-all-listed", "jp-all-listed-group"}):
        assert notice in attribution_for(pops, cfg), f"{sorted(pops)} の公開で第6条の一文が落ちる"


@pytest.mark.parametrize(
    "page",
    ["data.md", "sectors.md", "platforms.md", "en/data.md", "en/sectors.md", "en/platforms.md"],
)
def test_月を選ぶページは計測していない月を黙って飛ばさない(page):
    """月の選択肢は数字がある月だけを並べるので、計測しなかった月（2026-10 の
    国内）が黙って消える。2026-12-03 に「10 月が見当たらない」と問われた。"""
    text = (repo_root() / "site" / "src" / page).read_text(encoding="utf-8")
    assert "components/months.js" in text
    lang = "en" if page.startswith("en/") else "ja"
    assert f'monthNotice(population, months, month, "{lang}")' in text


def test_計測していない月の注記は日英そろっている():
    text = (repo_root() / "site/src/components/months.js").read_text(encoding="utf-8")
    assert "export function missingMonths" in text
    assert "この母集団で計測していない月" in text
    assert "Months with no measurement for this population" in text


@pytest.mark.parametrize("name", ["watchdog.yml", "ct-backfill.yml"])
def test_chain_dispatch_retries(name: str) -> None:
    """連鎖の次の回は、一時的な 5xx で切れないよう頼み直し付きで頼む（2026-12-10、
    HTTP 503 で見張り役の連鎖が1回切れた）。"""
    wf = (repo_root() / ".github" / "workflows" / name).read_text(encoding="utf-8")
    assert "gh workflow run watchdog.yml" not in wf
    assert "gh workflow run ct-backfill.yml" not in wf
    assert ".github/scripts/dispatch.sh" in wf


def test_dispatch_script_retries() -> None:
    script = (repo_root() / ".github" / "scripts" / "dispatch.sh").read_text(encoding="utf-8")
    assert "for wait in" in script
    assert "exit 1" in script


def test_late_schedule_does_not_measure_the_same_month_twice():
    """遅れて起動した schedule は、手で頼んだ同じ月の国内を測り直さない（2027-01-01）。"""
    import yaml

    path = repo_root() / ".github" / "workflows" / "monthly.yml"
    jobs = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]
    assert jobs["measure"]["needs"] == "late"
    assert "needs.late.outputs.skip" in jobs["measure"]["if"]
    script = jobs["late"]["steps"][0]["run"]
    # schedule の回だけを止める。手で頼んだ回は通す
    assert 'github.event_name }}" != "schedule"' in script
    # 国内だけを見る（jp-all-listed-group.yaml を拾わない）
    assert "jp-all-listed.yaml" in script
    # 自分自身と、失敗・取り消しの回は数えない
    assert "github.run_id" in script
    assert '.conclusion == \\"success\\"' in script
