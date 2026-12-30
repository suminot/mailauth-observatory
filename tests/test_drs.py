"""DRS（WhoisXML の Reverse WHOIS）の経路。**ネットワークには出ない。**"""

from __future__ import annotations

import json

import httpx
import pandas as pd
import pytest
from typer.testing import CliRunner

from mailauth.cli import app
from mailauth.drs_discover import _domain_id, measure, run, totals, write_outputs
from mailauth.exclusions import ExclusionEntry, ExclusionRegistry
from mailauth.resolver import StaticResolver, make_answer
from mailauth.sealed import SealedError, derive_key, read_sealed, seal, unseal
from mailauth.whoisxml import OrgLookup, ReverseWhoisClient, org_variants

KEY = "test-key-not-real"


# -- 暗号化 -----------------------------------------------------------------


def test_暗号化して戻せる():
    key = derive_key(KEY)
    blob = seal("トヨタ自動車 toyota.co.jp".encode(), key)
    assert b"toyota" not in blob
    assert unseal(blob, key).decode() == "トヨタ自動車 toyota.co.jp"


def test_鍵が違えば読まずに止める():
    blob = seal(b"x", derive_key(KEY))
    with pytest.raises(SealedError):
        unseal(blob, derive_key("another-key"))
    with pytest.raises(SealedError):
        unseal(b"plain text", derive_key(KEY))


def test_鍵のもとが空なら止める():
    with pytest.raises(SealedError):
        derive_key("  ")


# -- 社名の表記ゆれ -----------------------------------------------------------


def test_法人格は落とさず書き方だけを揃える():
    v = org_variants("Nintendo Co.,Ltd.")
    assert "Nintendo Co., Ltd." in v
    assert "Nintendo Company Limited" in v
    # 法人格を落とした名前は作らない（別会社に近づく）
    assert all(x.lower() != "nintendo" for x in v)
    # `Ltd.` だけを別の群として読み直さない
    assert "Nintendo Co. Limited" not in v


def test_大文字小文字だけの違いは1つにする():
    v = org_variants("KDDI CORPORATION")
    assert len({x.casefold() for x in v}) == len(v)
    assert "KDDI Corp." in v


def test_日本語の社名は空白を詰めたものも試す():
    want = ["トヨタ自動車 株式会社", "トヨタ自動車株式会社"]
    assert org_variants("トヨタ自動車 株式会社") == want
    assert org_variants("") == []


# -- 問い合わせ ---------------------------------------------------------------


def _client(handler, tmp_path=None, **kw):
    return ReverseWhoisClient(
        KEY,
        transport=httpx.MockTransport(handler),
        cache_dir=tmp_path,
        cache_key=derive_key(KEY) if tmp_path else None,
        sleep=lambda _s: None,
        **kw,
    )


def test_件数が0なら一覧を取らない():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body["mode"])
        # **鍵はヘッダで送り、本文に入れない**
        assert request.headers["X-Authentication-Token"] == KEY
        assert KEY not in request.content.decode()
        term = body["advancedSearchTerms"][0]
        assert term == {"field": "RegistrantContact.Organization", "term": "Foo Inc.",
                        "exactMatch": True}
        return httpx.Response(200, json={"domainsCount": 0})

    c = _client(handler)
    r = c.lookup("Foo Inc.")
    assert r.count == 0 and r.domains == []
    assert seen == ["preview"]
    assert (c.previews, c.purchases) == (1, 0)


def test_件数があれば一覧をページごとに取る():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["mode"] == "preview":
            return httpx.Response(200, json={"domainsCount": 3})
        if "searchAfter" not in body:
            return httpx.Response(200, json={"domainsCount": 3, "domainsList": ["A.co.jp", "b.com"],
                                             "nextPageSearchAfter": "p2"})
        assert body["searchAfter"] == "p2"
        return httpx.Response(200, json={"domainsCount": 3, "domainsList": ["c.jp"],
                                         "nextPageSearchAfter": None})

    c = _client(handler)
    r = c.lookup("Foo Inc.")
    assert r.domains == ["a.co.jp", "b.com", "c.jp"]
    assert not r.truncated
    assert c.purchases == 2


def test_ページの上限で止めたら取りきれていないと残す():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["mode"] == "preview":
            return httpx.Response(200, json={"domainsCount": 30000})
        return httpx.Response(200, json={"domainsList": ["x.com"], "nextPageSearchAfter": "more"})

    r = _client(handler, max_pages=2).lookup("Big Corp")
    assert r.truncated


def test_鍵が受け付けられなければ以後は引かない():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(403, json={"messages": "denied"})

    c = _client(handler)
    r = c.lookup("Foo Inc.")
    assert r.error_kind == "auth"
    assert c.lookup("Bar Inc.").error_kind == "stopped"
    assert len(calls) == 1
    # 鍵の値を誤りの文に入れない
    assert KEY not in (c.stopped or "")


def test_クレジットが無ければ止める():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"messages": "Insufficient DRS credits balance"})

    c = _client(handler)
    assert c.lookup("Foo Inc.").error_kind == "no_credits"
    assert c.stopped


def test_回数の上限は待って投げ直す():
    n = {"i": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        n["i"] += 1
        if n["i"] == 1:
            return httpx.Response(429)
        return httpx.Response(200, json={"domainsCount": 0})

    r = _client(handler).lookup("Foo Inc.")
    assert r.error is None and r.count == 0


def test_キャッシュは暗号化して社名をファイル名に出さない(tmp_path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body["mode"])
        if body["mode"] == "preview":
            return httpx.Response(200, json={"domainsCount": 1})
        return httpx.Response(200, json={"domainsList": ["foo.co.jp"]})

    c = _client(handler, tmp_path)
    assert c.lookup("Foo Inc.").domains == ["foo.co.jp"]
    files = list(tmp_path.iterdir())
    assert len(files) == 1
    assert "foo" not in files[0].name.lower()
    assert b"foo.co.jp" not in files[0].read_bytes()
    again = c.lookup("FOO  Inc.")
    assert again.from_cache and again.domains == ["foo.co.jp"]
    assert calls == ["preview", "purchase"]


# -- 全体 ---------------------------------------------------------------------


def _entities():
    return pd.DataFrame(
        [
            {"entity_id": "e1", "name": "フー株式会社", "name_en": "Foo Co., Ltd.",
             "securities_code": "1111", "common12_label": "情報通信・サービスその他",
             "official_domain": "foo.co.jp", "alt_domains": [], "status": "active",
             "is_duplicate_of": None},
            {"entity_id": "e2", "name": "バー株式会社", "name_en": "Bar Corporation",
             "securities_code": "2222", "common12_label": "金融（除く銀行）",
             "official_domain": "bar.co.jp", "alt_domains": ["bar-old.jp"], "status": "active",
             "is_duplicate_of": None},
            {"entity_id": "e3", "name": "除外株式会社", "name_en": "Optout Inc.",
             "securities_code": "3333", "common12_label": "", "official_domain": "optout.jp",
             "alt_domains": [], "status": "active", "is_duplicate_of": None},
        ]
    )


def _lookup(table):
    def lookup(term: str) -> OrgLookup:
        return OrgLookup(term=term, count=len(table.get(term, [])), domains=table.get(term, []))

    return lookup


def test_まだ測っていないものだけを測る():
    table = {
        "Foo Co., Ltd.": ["foo.co.jp", "foo-shop.jp", "www.foo-brand.com"],
        "フー株式会社": ["foo-shop.jp"],
        "Bar Corporation": ["bar-old.jp", "bar-measured.com", "spam-excluded.com"],
        "Optout Inc.": ["optout-x.com"],
    }
    facts = pd.DataFrame({"domain_id": [_domain_id("e2", "bar-measured.com")]})
    excluded = ExclusionRegistry(
        available=True,
        entries=[ExclusionEntry(domain="spam-excluded.com"),
                 ExclusionEntry(entity_id="e3", scope="entity")],
    )
    resolver = StaticResolver({
        ("foo-shop.jp", "MX"): make_answer("foo-shop.jp", "MX", ["mx.foo.co.jp."]),
        ("_dmarc.foo-shop.jp", "TXT"): make_answer(
            "_dmarc.foo-shop.jp", "TXT", ["v=DMARC1; p=none"]),
        ("foo-brand.com", "TXT"): make_answer("foo-brand.com", "TXT", ["v=spf1 -all"]),
        ("_dmarc.foo-brand.com", "TXT"): make_answer("_dmarc.foo-brand.com", "TXT",
                                                     ["v=DMARC1; p=reject"]),
    })
    results, rows, summary = run(
        _entities(), facts, population="jp-all-listed", month="2026-12",
        lookup=_lookup(table), resolver=resolver, excluded=excluded,
    )
    assert summary.excluded_entities == 1
    assert [r.entity_id for r in results] == ["e1", "e2"]
    got = {(r.entity_id, r.domain): (r.mx, r.spf, r.dmarc) for r in rows}
    assert got == {
        ("e1", "foo-shop.jp"): ("yes", "none", "p=none"),
        ("e1", "foo-brand.com"): ("no", "-all", "p=reject"),
    }
    e1, e2 = results
    assert (e1.found, e1.known, e1.new) == (3, 1, 2)
    # 前の公式サイト・すでに測ったもの・除外の申し出があったものは測らない
    assert (e2.found, e2.known, e2.new) == (2, 2, 0)
    t = totals(results, rows)
    assert t["new_with_mx"] == 1 and t["new_mx_no_dmarc"] == 0
    assert t["new_no_mail_defended"] == 1


def test_上限を超えた分は数だけ残す():
    table = {"Foo Co., Ltd.": [f"foo{i}.com" for i in range(5)]}
    results, rows, _ = run(
        _entities().head(1), None, population="jp-all-listed", month="2026-12",
        lookup=_lookup(table), resolver=StaticResolver(), max_new_per_entity=2,
    )
    assert len(rows) == 2
    assert results[0].new == 5 and results[0].over_limit == 3


def test_鍵が受け付けられなければそこで終える():
    def lookup(term: str) -> OrgLookup:
        return OrgLookup(term=term, error="鍵が受け付けられない", error_kind="auth")

    results, rows, summary = run(
        _entities(), None, population="jp-all-listed", month="2026-12",
        lookup=lookup, resolver=StaticResolver(),
        client_stats=lambda: {"stopped": "鍵が受け付けられない（HTTP 403）"},
    )
    # 並べて引くので、止まる前に引き始めた会社の分は返る。測りはしない
    assert 1 <= len(results) <= 2 and rows == []
    assert summary.stopped


def test_引けなかったものは引けずとする():
    down = make_answer("x.com", "MX", observed=False, rcode="SERVFAIL")
    r = StaticResolver({("x.com", "MX"): down})
    assert measure("x.com", r)[0] == "unknown"


def test_書き出すものは暗号化し要約には社名もドメインも入れない(tmp_path):
    table = {"Foo Co., Ltd.": ["foo-shop.jp"]}
    results, rows, summary = run(
        _entities().head(1), None, population="jp-all-listed", month="2026-12",
        lookup=_lookup(table), resolver=StaticResolver(),
    )
    key = derive_key(KEY)
    paths = write_outputs(tmp_path, results, rows, summary, key)
    for name in ("detail", "html"):
        raw = paths[name].read_bytes()
        assert b"foo-shop" not in raw and "フー".encode() not in raw
    html = read_sealed(paths["html"], key).decode()
    assert "foo-shop.jp" in html and "組織の外に共有しないでください" in html
    assert 'name="robots" content="noindex' in html
    plain = paths["summary"].read_text(encoding="utf-8")
    assert "foo" not in plain.lower() and "フー" not in plain
    detail = json.loads(read_sealed(paths["detail"], key))
    assert detail["rows"][0]["domain"] == "foo-shop.jp"


def test_鍵が無ければ何もしない(tmp_path, monkeypatch):
    monkeypatch.delenv("MAILAUTH_WHOISXML_API_KEY", raising=False)
    p = tmp_path / "e.parquet"
    _entities().to_parquet(p)
    args = ["drs-discover", "--entities", str(p), "--population", "jp-all-listed",
            "--out", str(tmp_path / "o"), "--run", "2026-12"]
    out = CliRunner().invoke(app, args)
    assert out.exit_code == 0
    assert "設定されていない" in out.output
    assert not (tmp_path / "o").exists()


def test_戻すときは中身を画面に出さない(tmp_path, monkeypatch):
    monkeypatch.setenv("MAILAUTH_WHOISXML_API_KEY", KEY)
    src = tmp_path / "a.sealed"
    src.write_bytes(seal(b"<p>secret.example</p>", derive_key(KEY)))
    out = CliRunner().invoke(app, ["drs-unseal", str(src), str(tmp_path / "x" / "a.html")])
    assert out.exit_code == 0
    assert "secret.example" not in out.output
    assert (tmp_path / "x" / "a.html").read_bytes() == b"<p>secret.example</p>"


# -- ワークフロー ---------------------------------------------------------------


def _wf(name: str) -> str:
    from mailauth.paths import repo_root

    return (repo_root() / ".github" / "workflows" / name).read_text(encoding="utf-8")


def test_成果物には暗号化したものしか置かない():
    import yaml

    wf = yaml.safe_load(_wf("drs-discover.yml"))
    uploads = [
        s for s in wf["jobs"]["discover"]["steps"]
        if str(s.get("uses", "")).startswith("actions/upload-artifact")
    ]
    assert uploads, "結果を成果物にしていない"
    for step in uploads:
        paths = str(step["with"]["path"]).split()
        assert paths and all(p.endswith(".sealed") for p in paths), paths


def test_DRSの結果を置いたら認証の内側か確かめる():
    text = _wf("deploy.yml")
    assert "- name: DRS の結果を置く（Basic 認証の内側）" in text
    check = text[text.index("- name: Basic 認証が効いていることを確かめる"):]
    assert "steps.drs.outputs.placed" in check and "drs/jp/" in check
    # 個社別明細と同じ場所の下に置く（認証の確認がそこを叩く）
    step = text[text.index("- name: DRS の結果を置く（Basic 認証の内側）"):]
    step = step[: step.index("- name:", 10)]
    assert 'site/dist/$DPATH/drs/' in step
    assert "continue-on-error: true" in step
