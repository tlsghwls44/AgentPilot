import json
import sqlite3
import subprocess
from contextlib import closing

import pytest
from typer.testing import CliRunner

from agentpilot.cli import app
from agentpilot.herdr import HerdrAdapter, HerdrError
from agentpilot.projects import project, register
from agentpilot.storage import database_path


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "app"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected process"))


def cli(*args, fail=False):
    result = CliRunner().invoke(app, ["pool", *args])
    if fail:
        assert result.exit_code != 0
        return
    assert result.exit_code == 0, (result.output, result.exception)
    return json.loads(result.stdout)


def test_registration():
    assert not any(p["registered"] for p in cli("providers"))
    cli("add-provider", "agy")
    cli("add", "dev", "codex", "--role", "coder", "--role", "pm", "--alias", "dev-a")
    cli("add", "dev", "agy", "--role", "reviewer", fail=True)
    cli("add", "review", "claude", "--role", "reviewer", "--alias", "dev-a", fail=True)
    cli("add", "demo", "agy", "--role", "owner", fail=True)
    cli("add", "demo", "agy", fail=True)
    cli("add-provider", "other", fail=True)
    assert [p["registered"] for p in cli("providers")] == [False, True, True]
    assert cli("candidates", "reviewer")["agents"] == []
    assert cli("candidates", "pm")["agents"] == cli("candidates", "coder")["agents"]
    item = cli("list")["agents"][0]
    assert item["availability"] == "not_checked" and not item["available"]


def test_project_filters(tmp_path):
    target = tmp_path / "source"
    target.mkdir()
    pid = register(target, None, 50, {"roles": {"coder": "dev"}})["id"]
    for name in ("dev", "another"):
        cli("add", name, "codex", "--role", "coder", "--role", "pm")
    assert len(cli("candidates", "coder")["agents"]) == 2
    selected = cli("candidates", "coder", "--project", pid)["agents"]
    assert len(selected) == 1 and selected[0]["id"] == "dev"
    assert cli("candidates", "pm", "--project", pid)["agents"] == []
    project(pid, active=False)
    cli("candidates", "coder", "--project", pid, fail=True)


def test_mock_no_stale_availability():
    for provider, alias in zip(
        ("claude", "codex", "agy"), ("mock-a", "mock-b", "mock-c"), strict=True
    ):
        cli("add", provider, provider, "--role", "pm", "--alias", alias)
    cli("add", "missing", "agy", "--role", "pm", "--alias", "other")
    cli("add", "unlinked", "agy", "--role", "pm")
    result = cli("candidates", "pm", "--source", "mock")
    assert result["source"] == "mock"
    assert {r["id"]: r["availability"] for r in result["agents"]} == {
        "claude": "available",
        "codex": "working",
        "agy": "exhausted",
        "missing": "unobserved",
        "unlinked": "unlinked",
    }
    assert not any(a["available"] for a in cli("list")["agents"])


@pytest.mark.parametrize(
    "changes,expected",
    [
        ({}, "available"),
        ({"agent_status": "done"}, "done"),
        ({"agent_status": "blocked"}, "blocked"),
        ({"agent_status": "future"}, "unknown"),
        ({"agent": "claude"}, "ambiguous"),
        ({"agent": None}, "ambiguous"),
        ({"launch_pending": True}, "not_ready"),
        ({"interactive_ready": False}, "not_ready"),
        ({"screen_detection_skipped": True}, "not_ready"),
        ({"name": None}, "unobserved"),
    ],
)
def test_observations(monkeypatch, changes, expected):
    cli("add", "member", "agy", "--role", "reviewer", "--alias", "pilot")
    row = {
        "agent": "antigravity-cli",
        "agent_status": "idle",
        "interactive_ready": True,
        "name": "pilot",
        "workspace_id": "w1",
        "terminal_id": "t1",
        "pane_id": "w1:p1",
        "agent_session": {
            "agent": "agy",
            "kind": "id",
            "source": "mock",
            "value": "sensitive-ref",
        },
        **changes,
    }
    monkeypatch.setattr(HerdrAdapter, "__init__", lambda self: None)
    monkeypatch.setattr(HerdrAdapter, "_rows", lambda self, key: [row])
    item = cli("list", "--source", "herdr")["agents"][0]
    assert item["availability"] == expected
    assert item["available"] is (expected == "available")
    if item["available"]:
        assert item["has_session_id"] and item["quota"] == "unknown"
    assert "sensitive-ref" not in json.dumps(item)
    assert b"sensitive-ref" not in database_path().read_bytes()
    row.pop("interactive_ready")
    row.update(
        agent="agy",
        agent_status="idle",
        name="pilot",
        launch_pending=False,
        screen_detection_skipped=False,
    )
    assert cli("list", "--source", "herdr")["agents"][0]["availability"] == "readiness_unknown"
    monkeypatch.setattr(HerdrAdapter, "_rows", lambda self, key: [row, row])
    assert cli("list", "--source", "herdr")["agents"][0]["availability"] == "ambiguous"


def test_disconnect(monkeypatch):
    cli("add", "member", "agy", "--role", "reviewer", "--alias", "pilot")

    def timeout(self):
        raise HerdrError("timeout")

    monkeypatch.setattr(HerdrAdapter, "__init__", timeout)
    result = cli("list", "--source", "herdr")
    assert result["error"] == "timeout"
    assert result["agents"][0]["availability"] == "disconnected"
    assert not result["agents"][0]["available"]


def test_upgrade_preserves_projects(tmp_path):
    folder = tmp_path / "test"
    folder.mkdir()
    key = register(folder, None, 50, {})["id"]
    with closing(sqlite3.connect(database_path())) as db, db:
        db.execute("DROP TABLE git_baselines")
        db.execute("DROP TABLE handoffs")
        db.execute("DROP TABLE checkpoints")
        db.execute("DROP INDEX task_project_key")
        db.execute("DROP TABLE role_assignments")
        db.execute("DROP TABLE agents")
        db.execute("DROP TABLE providers")
        db.execute("PRAGMA user_version=2")
    cli("add", "dev", "codex", "--role", "coder")
    assert project(key)["name"] == "test"
