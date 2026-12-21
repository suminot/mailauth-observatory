"""起動漏れの見張り役（2026-11-08）。ネットワークに出ない。"""

from __future__ import annotations

import datetime as dt

from mailauth.watchdog import Run, decide

UTC = dt.UTC
NOW = dt.datetime(2026, 11, 8, 10, 0, tzinfo=UTC)
GOLD_ALL = {"jp-all-listed", "us-all-listed", "jp-all-listed-group"}


def _run(wf, status, minutes_ago, title=""):
    return Run(workflow=wf, status=status, conclusion=None,
               created_at=NOW - dt.timedelta(minutes=minutes_ago), title=title)


def _decide(runs, now=NOW, gold=GOLD_ALL, group=True):
    return decide(now, runs, month="2026-11", gold_populations=gold, has_group_list=group)


def test_補充が50分より長く起動していなければ頼む():
    acts = _decide([_run("ct-backfill.yml", "completed", 70)])
    assert [a.workflow for a in acts] == ["ct-backfill.yml"]
    assert acts[0].inputs == {"run_id": "2026-11"}


def test_補充が走っているか待っていれば頼まない():
    assert _decide([_run("ct-backfill.yml", "completed", 70),
                    _run("ct-backfill.yml", "queued", 1)]) == []
    assert _decide([_run("ct-backfill.yml", "completed", 20)]) == []


def test_月のgoldに母集団が無ければ月次計測を1本だけ頼む():
    acts = _decide([_run("ct-backfill.yml", "in_progress", 1)], gold={"jp-all-listed"})
    assert [a.inputs.get("population") for a in acts] == ["configs/populations/us-all-listed.yaml"]
    assert acts[0].inputs["publish"] == "yes"


def test_月次計測が走っている間は頼まない():
    runs = [_run("ct-backfill.yml", "in_progress", 1), _run("monthly.yml", "in_progress", 5)]
    assert _decide(runs, gold=set()) == []


def test_来ているはずの時刻より前は頼まない():
    early = dt.datetime(2026, 11, 1, 8, 0, tzinfo=UTC)
    runs = [_run("ct-backfill.yml", "in_progress", 1)]
    assert _decide(runs, now=early, gold=set()) == []


def test_落ちた母集団は12時間あけてから頼み直す():
    runs = [_run("ct-backfill.yml", "in_progress", 1),
            _run("monthly.yml", "completed", 60,
                 "月次計測 2026-11 configs/populations/us-all-listed.yaml")]
    gold = {"jp-all-listed", "jp-all-listed-group"}
    assert _decide(runs, gold=gold) == []
    runs[1].created_at = NOW - dt.timedelta(hours=13)
    assert [a.inputs["population"] for a in _decide(runs, gold=gold)] == [
        "configs/populations/us-all-listed.yaml"]


def test_子会社の一覧が無ければグループ会社は頼まない():
    runs = [_run("ct-backfill.yml", "in_progress", 1)]
    assert _decide(runs, gold={"jp-all-listed", "us-all-listed"}, group=False) == []


def test_見張り役は補充と違う分に1時間に2回起動する():
    import yaml

    from mailauth.paths import repo_root

    wf = yaml.safe_load((repo_root() / ".github/workflows/watchdog.yml").read_text())
    on = wf.get("on") or wf.get(True)
    cron = on["schedule"][0]["cron"]
    backfill = yaml.safe_load((repo_root() / ".github/workflows/ct-backfill.yml").read_text())
    bon = backfill.get("on") or backfill.get(True)
    b_minute = bon["schedule"][0]["cron"].split()[0]
    minutes = cron.split()[0].split(",")
    assert len(minutes) == 2 and b_minute not in minutes


def test_見張り役は終わり際に次の見張り役を頼む():
    """schedule はほとんど来ないので、連鎖でつなぐ（2026-11-08）。"""
    import yaml

    from mailauth.paths import repo_root

    wf = yaml.safe_load((repo_root() / ".github/workflows/watchdog.yml").read_text())
    job = wf["jobs"]["watch"]
    last = job["steps"][-1]
    assert last.get("if") == "always()"
    # 一時的な 5xx で連鎖が切れないよう、頼み直し付きで頼む（2026-12-10、HTTP 503）
    assert ".github/scripts/dispatch.sh watchdog.yml" in last["run"]
    sleep = int(last["run"].split("sleep ")[1].split()[0])
    # 待つ時間と頼み直しの待ち（最大 300 秒）が job の上限に収まる
    # （収まらないと次を頼む前に落ちる）
    assert sleep + 300 + 10 * 60 < job["timeout-minutes"] * 60
    assert wf["concurrency"]["group"] == "watchdog"
    assert wf["concurrency"]["cancel-in-progress"] is False


def test_宙に浮いた古い待ちは動いていると数えない():
    """2026-12-07 19:17 の補充は、ジョブを作られないまま queued で8時間止まり、
    取り消しも削除もできなかった。これを動いていると数えると補充を二度と頼まない。"""
    runs = [_run("ct-backfill.yml", "completed", 70),
            _run("ct-backfill.yml", "queued", 60 * 8)]
    assert [a.workflow for a in _decide(runs)] == ["ct-backfill.yml"]
    # 頼んだばかりの待ちは、これまでどおり動いていると数える
    runs[1].created_at = NOW - dt.timedelta(minutes=5)
    assert _decide(runs) == []


def test_20分より長い待ちは止まっていると見て頼む():
    """2026-12-21 01:22 の補充はジョブを作られないまま queued で止まった。
    最後に本当に動いた回（00:59）から数え、止まった回は起動したと数えない。"""
    runs = [_run("ct-backfill.yml", "completed", 61),
            _run("ct-backfill.yml", "queued", 25)]
    assert [a.workflow for a in _decide(runs)] == ["ct-backfill.yml"]
    assert "61 分前" in _decide(runs)[0].reason
    # 本当に動いた回が新しければ、止まった回があっても頼まない
    runs[0].created_at = NOW - dt.timedelta(minutes=30)
    assert _decide(runs) == []
    # 前の回が走っている間の並びの待ちは、長くても頼まない
    assert _decide([_run("ct-backfill.yml", "in_progress", 70),
                    _run("ct-backfill.yml", "pending", 40)]) == []


def test_補充の側から見て見張り役が45分起動していなければ頼む():
    """2026-12-20 22:19 と 12-21 02:00 の見張り役は、ジョブを作られないまま止まった。"""
    runs = [_run("watchdog.yml", "completed", 60), _run("watchdog.yml", "queued", 33)]
    acts = [a for a in _decide(runs) if a.workflow == "watchdog.yml"]
    assert len(acts) == 1 and acts[0].inputs == {}
    assert "60 分前" in acts[0].reason
    # 連鎖が生きていれば頼まない
    assert not [a for a in _decide([_run("watchdog.yml", "completed", 30)])
                if a.workflow == "watchdog.yml"]
    assert not [a for a in _decide([_run("watchdog.yml", "in_progress", 50)])
                if a.workflow == "watchdog.yml"]
    # 頼んだばかりの待ちは動いていると数える
    assert not [a for a in _decide([_run("watchdog.yml", "completed", 60),
                                    _run("watchdog.yml", "queued", 2)])
                if a.workflow == "watchdog.yml"]


def test_見張り役の一覧が無ければ見張り役を頼まない():
    """見張り役は自分の一覧を取らない。渡されないときは何も言わない。"""
    assert _decide([_run("ct-backfill.yml", "in_progress", 1)]) == []


def test_補充は見張り役を見張る():
    from pathlib import Path

    import yaml
    wf = yaml.safe_load(Path(".github/workflows/ct-backfill.yml").read_text(encoding="utf-8"))
    steps = wf["jobs"]["backfill"]["steps"]
    names = [s.get("name") for s in steps]
    i = names.index("見張り役が動いているか確かめる")
    step = steps[i]
    assert "--only watchdog.yml" in step["run"]
    assert ".github/scripts/dispatch.sh watchdog.yml" in step["run"]
    assert step["continue-on-error"] is True
    # 待ってから続きを頼む段（20 分眠る）より前に見る
    assert i < names.index("取れなかった回は待ってから続きを頼む")


def test_長く走っている実行は古くても動いていると数える():
    runs = [_run("ct-backfill.yml", "in_progress", 60 * 5)]
    assert _decide(runs) == []


def test_宙に浮いた月次計測の待ちは月次計測を止めない():
    runs = [_run("ct-backfill.yml", "in_progress", 1),
            _run("monthly.yml", "queued", 60 * 8,
                 "月次計測 2026-11 configs/populations/jp-all-listed.yaml")]
    gold = {"jp-all-listed", "jp-all-listed-group"}
    assert [a.inputs["population"] for a in _decide(runs, gold=gold)] == [
        "configs/populations/us-all-listed.yaml"]


def test_最後まで通ったのにgoldが無い母集団は36時間あけてから頼み直す():
    """公開前の点検で止めた月（たいていは CT の積み残し）。積み残しが減れば補充が
    流し直しを頼むので、見張り役は保険にとどめる（2026-12-03〜04 の米国）。"""
    title = "月次計測 2026-11 configs/populations/us-all-listed.yaml"
    withheld = Run(workflow="monthly.yml", status="completed", conclusion="success",
                   created_at=NOW - dt.timedelta(hours=13), title=title)
    runs = [_run("ct-backfill.yml", "in_progress", 1), withheld]
    gold = {"jp-all-listed", "jp-all-listed-group"}
    assert _decide(runs, gold=gold) == []
    withheld.created_at = NOW - dt.timedelta(hours=37)
    assert [a.inputs["population"] for a in _decide(runs, gold=gold)] == [
        "configs/populations/us-all-listed.yaml"]


def test_落ちた試行は12時間で頼み直す():
    title = "月次計測 2026-11 configs/populations/us-all-listed.yaml"
    failed = Run(workflow="monthly.yml", status="completed", conclusion="failure",
                 created_at=NOW - dt.timedelta(hours=13), title=title)
    runs = [_run("ct-backfill.yml", "in_progress", 1), failed]
    gold = {"jp-all-listed", "jp-all-listed-group"}
    assert [a.inputs["population"] for a in _decide(runs, gold=gold)] == [
        "configs/populations/us-all-listed.yaml"]
