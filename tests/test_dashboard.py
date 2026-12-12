"""Disposable local state only; no external command, network or real sessions."""

import json
import os
import shutil
import socket
import subprocess
import sys
from io import StringIO
from pathlib import Path

import pytest
from rich.cells import cell_len
from rich.console import Console
from typer.testing import CliRunner

from agentpilot import assignments, dashboard, dashboard_cli, pool, projects
from agentpilot.cli import app
from agentpilot.mock import MockAdapter
from agentpilot.storage import database_path, registry
from agentpilot.workflow import Workflow


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))


@pytest.fixture
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("external access")

    monkeypatch.setattr(socket, "getaddrinfo", unexpected)
    monkeypatch.setattr(socket.socket, "connect", unexpected)
    monkeypatch.setattr(subprocess, "Popen", unexpected)


def invoke(*args, deny=False):
    result = CliRunner().invoke(app, ["dashboard", *args])
    assert result.exit_code == (2 if deny else 0), result.exception
    assert "private" not in result.output and "Traceback" not in result.output
    return result.output


@pytest.fixture
def sample(tmp_path):
    ids = []
    for name, priority in [("private-one", 90), ("private-two", 10)]:
        root = tmp_path / name
        root.mkdir()
        ids.append(projects.register(root, "private[red]" + "한글" * 400, priority, {})["id"])
    p, other = ids
    pool.register("private-agent", pool.Provider.CLAUDE, [pool.Role.CODER], "mock-a")
    with registry(database_path()) as db:
        w = Workflow(db)
        active = w.create(p, "private" + "작업" * 900, "private-scope")["id"]
        grant = w.request(active, "implementation", "private-agent")["id"]
        w.resolve(grant, approve=True, reason="private-reason")
        pending = w.create(p, "private-pending", "other")["id"]
        w.request(pending, "implementation", "private-agent")
        foreign = w.create(other, "private-foreign", "unrelated")["id"]
    assignments.assign(active, pool.Role.CODER, "private-agent", MockAdapter())
    with registry(database_path()) as db:
        w = Workflow(db)
        w.record(grant)
        w.event(p, "note", task=active, note="private-log")
    return p, other, active, pending, foreign


def test_empty_and_error(offline, tmp_path):
    path = database_path()
    assert not json.loads(invoke("--json"))["projects"]
    assert "프로젝트가 없습니다" in invoke()
    invoke("--project", "private-invalid", deny=True)
    invoke("--tui", deny=True)
    invoke("--tui", "--json", deny=True)
    assert not path.parent.exists()
    path.parent.mkdir(parents=True)
    path.write_bytes(b"private-damaged")
    invoke("--json", deny=True)
    assert path.read_bytes() == b"private-damaged"


def test_snapshot(sample, offline):
    p, other, active, pending, foreign = sample
    before = database_path().read_bytes()
    result = json.loads(invoke("--json"))
    assert result["source"] == "local" and result["read_only"]
    assert result["execution"] == result["quota"] == result["remote"] == "unknown"
    assert [row["id"] for row in result["projects"]] == [p, other]
    output = invoke("--project", p, "--json")
    assert foreign not in output and other not in output
    (project,) = json.loads(output)["projects"]
    assert project["pending"] == project["reserved"] == 1
    assert project["total"] == 2 and not project["attention"]
    owner, worker = project["tasks"]
    assert owner["id"] == pending and owner["reasons"] == ["owner"]
    assert worker["id"] == active and worker["state"] == "implementing"
    (agent,) = worker["reservations"]
    assert agent["provider"] == "claude" and agent["quota"] == agent["execution"] == "unknown"
    assert "claude" not in invoke("--project", other)
    assert before == database_path().read_bytes()


def test_wait_and_stale_approval(sample, offline):
    p, _, active, pending, _ = sample
    with registry(database_path()) as db:
        Workflow(db).submit(active, "private-artifact")
        db.execute("UPDATE approvals SET fingerprint='invalid' WHERE task_id=?", (pending,))
    result = dashboard.snapshot(p)["projects"][0]
    assert result["attention"] == 2 and result["pending"] == 0 and result["review"] == 1
    tasks = {row["id"]: row for row in result["tasks"]}
    assert "reservation_left" in tasks[active]["reasons"]
    assert tasks[pending]["approval"]["status"] == "unverified"
    assert "approval_unverified" in tasks[pending]["reasons"]


def test_old_reservation_and_git_attempt(sample, offline):
    p, _, active, _, _ = sample
    with registry(database_path()) as db:
        w = Workflow(db)
        w.revise(active, "new scope")
        w.event(p, "git_attempt", task=active, approval="synthetic")
    row = dashboard.snapshot(p)["projects"][0]["tasks"][0]
    assert row["attention"] and set(row["reasons"]) == {"git_unresolved", "stale_assignment"}
    with registry(database_path()) as db:
        Workflow(db).event(p, "git_committed", task=active, approval="synthetic")
    assert "git_unresolved" not in dashboard.snapshot(p)["projects"][0]["tasks"][0]["reasons"]


def test_inactive_and_old_schema(sample, offline):
    p = sample[0]
    projects.project(p, active=False)
    result = dashboard.snapshot(p)["projects"][0]
    assert not result["active"] and all("inactive" in t["reasons"] for t in result["tasks"])
    with registry(database_path()) as db:
        db.execute("PRAGMA user_version=6")
    before = database_path().read_bytes()
    invoke(deny=True)
    assert before == database_path().read_bytes()


@pytest.mark.parametrize("width", [24, 40, 88, 120])
def test_korean_width(sample, offline, width):
    data = dashboard.snapshot(sample[0])
    out = StringIO()
    console = Console(file=out, width=width, force_terminal=False)
    console.print(dashboard_cli.render(data, width))
    output = out.getvalue()
    assert "승인 대기" in output and "잔량" in output
    assert "private" not in output and "[red]" not in output and "한글" not in output
    assert all(cell_len(line) <= width for line in output.splitlines())


def test_tui_navigation(sample, offline, monkeypatch):
    p, other, active, pending, foreign = sample
    before = database_path().read_bytes()
    stream = StringIO()
    console = Console(
        file=stream, width=42, height=24, force_terminal=True, legacy_windows=False
    )
    keys = iter("jknprq")
    monkeypatch.setattr(dashboard_cli.typer, "getchar", lambda: next(keys))
    dashboard_cli.interactive(console, None)
    output = stream.getvalue()
    assert all(key[:8] in output for key in (p, other, active, pending, foreign))
    assert "private" not in output and "종료" in output
    assert before == database_path().read_bytes()


def test_selected_task_survives_reordering(sample, offline):
    p, other, active, pending, _ = sample
    original = dashboard.snapshot()["projects"]
    assert original[0]["tasks"][1]["id"] == active
    with registry(database_path()) as db:
        Workflow(db).event(p, "git_attempt", task=active, approval="fixture")
    refreshed = dashboard.snapshot()["projects"]
    assert refreshed[0]["tasks"][1]["id"] == pending
    assert dashboard_cli._retain_selection(original, refreshed[::-1], 0, 1) == (1, 0)
    assert dashboard_cli._retain_selection(original, [], 0, 1) == (0, 0)


def test_verified_to_completed(tmp_path, offline):
    folder = tmp_path / "project"
    folder.mkdir()
    key = projects.register(folder, None, 50, {})["id"]
    assert "등록된 작업 없음" in invoke()
    with registry(database_path()) as db:
        w = Workflow(db)
        task = w.create(key, "private", "scope")["id"]
        grant = w.request(task, "implementation", "dev")["id"]
        w.resolve(grant, approve=True, reason="fixture")
    row = dashboard.snapshot(key)["projects"][0]["tasks"][0]
    assert row["approval"]["status"] == "approved" and row["state"] == "ready"
    with registry(database_path()) as db:
        w = Workflow(db)
        w.record(grant)
        w.submit(task, "private-artifact")
    assert dashboard.snapshot(key)["projects"][0]["tasks"][0]["reasons"] == ["review"]
    with registry(database_path()) as db:
        w = Workflow(db)
        w.review(task, "reviewer", "private-artifact", passed=True, reason="fixture")
        w.finish(task)
    report = dashboard.snapshot(key)["projects"][0]
    assert report["completed"] == report["total"] == 1
    assert report["pending"] == report["attention"] == report["review"] == 0


def test_tui_filtered(sample, offline, monkeypatch):
    p, other, _, _, foreign = sample
    output = StringIO()
    console = Console(
        file=output, width=40, height=24, force_terminal=True, legacy_windows=False
    )
    keys = iter("pnjrq")
    monkeypatch.setattr(dashboard_cli.typer, "getchar", lambda: next(keys))
    dashboard_cli.interactive(console, p)
    assert p[:8] in output.getvalue()
    assert other[:8] not in output.getvalue() and foreign[:8] not in output.getvalue()


def test_process(sample, tmp_path):
    p, other, *_ = sample
    if os.environ.get("AGENTPILOT_TEST_EXE") == "1":
        exe = tmp_path / "AgentPilot.exe"
        shutil.copyfile(Path(__file__).resolve().parents[1] / "dist" / exe.name, exe)
        entry = [exe]
    elif os.name == "nt":
        entry = [Path(sys.executable).with_name("agentpilot.exe")]
    else:
        entry = [sys.executable, "-IB", "-m", "agentpilot"]
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "LOCALAPPDATA") if k in os.environ}
    env.update(PATH="", TEMP=str(tmp_path), TMP=str(tmp_path), PYTHONUTF8="0", COLUMNS="40")

    def run(*args):
        result = subprocess.run(
            [*entry, "dashboard", "--project", p, *args],
            env=env,
            input=b"",
            capture_output=True,
            timeout=60,
            check=True,
        )
        text = result.stdout.decode("utf8")
        assert "private" not in text and other[:8] not in text
        return text

    before = database_path().read_bytes()
    assert json.loads(run("--json"))["projects"][0]["reserved"] == 1
    assert "승인 대기" in run()
    assert before == database_path().read_bytes()
