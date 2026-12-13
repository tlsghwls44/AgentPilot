import json
from io import StringIO

from rich.console import Console
from typer.testing import CliRunner

from agentpilot import checkpoints, dashboard_cli, handoffs, projects
from agentpilot.cli import app
from agentpilot.pool import Role
from agentpilot.storage import database_path, registry
from agentpilot.workflow import Workflow


def run(*args):
    r = CliRunner().invoke(app, ["dashboard", *args])
    assert not r.exit_code, r.output
    return r.stdout


def test_pm_board(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "state"))
    ids = []
    for i in range(5):
        root = tmp_path / f"예제{i}"
        root.mkdir()
        p = projects.register(root, None, 90 - i, {})["id"]
        with registry(database_path()) as db:
            w = Workflow(db)
            t = w.create(p, f"작업{i}", f"범위{i}")["id"]
            ids.append((p, t))
            w.decision(p, f"결정{i}", f"근거{i}")
            grant = w.request(t, "implementation", "dev")["id"]
            if i in (1, 2, 3):
                w.resolve(grant, approve=True, reason="ok")
                w.record(grant)
                if i in (1, 3):
                    w.submit(t, "artifact")
                if i == 3:
                    w.review(t, "reviewer", "artifact", passed=True, reason="ok")
                    w.finish(t)
        if i in (0, 4):
            cp = checkpoints.save(p, t, "done", f"조치{i}")["id"]
            handoffs.create(p, t, cp, Role.PM, decision=f"메모{i}")
    with registry(database_path()) as db:
        Workflow(db).revise(ids[4][1], "새 범위")
    before = database_path().read_bytes()
    rows = json.loads(run("--pm", "--json"))["projects"]
    assert [r["tasks"][0]["state"] for r in rows] == [
        "pending",
        "waiting_review",
        "implementing",
        "completed",
        "draft",
    ]
    assert [len(r["owner_queue"]) for r in rows] == [1, 0, 0, 0, 0]
    assert [r["tasks"][0]["group"] for r in rows] == [
        "todo",
        "progress",
        "progress",
        "done",
        "todo",
    ]
    assert rows[2]["tasks"][0]["attention"]
    assert all(r["last_activity"] for r in rows)
    overview = run("--pm")
    assert all(f"작업{i}" in overview for i in range(5))
    assert "구현자 배정 기록 없음" in overview and "승인 대기" in overview
    info = run("--pm", "--project", ids[0][0])
    for word in ("범위0", "조치0", "메모0", "결정0", "근거0", "UTC"):
        assert word in info
    assert "결정1" not in info and "작업1" not in info
    old = run("--pm", "--project", ids[4][0], "--json")
    assert "메모4" not in old and "조치4" not in old
    row = json.loads(old)["projects"][0]
    assert row["tasks"][0]["next_source"] == "suggestion"
    assert row["tasks"][0]["scope"] == "새 범위" and "decisions" not in row["tasks"][0]
    assert "가용성 미확인" in run("--roles")
    assert "범위0" not in run("--json")
    keys = iter("dunrq")
    monkeypatch.setattr(dashboard_cli.typer, "getchar", lambda: next(keys))
    stream = StringIO()
    dashboard_cli.interactive(
        Console(file=stream, width=38, height=14, force_terminal=True, legacy_windows=False),
        None,
        "pm",
    )
    assert "작업0" in stream.getvalue() and "작업1" in stream.getvalue()
    assert before == database_path().read_bytes()
