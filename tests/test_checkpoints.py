import json
import socket
import sqlite3
import subprocess
from contextlib import closing
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from agentpilot import assignments, pool, projects
from agentpilot.cli import app
from agentpilot.mock import MockAdapter
from agentpilot.storage import database_path, registry
from agentpilot.workflow import Workflow


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected process or network access")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "로컬 저장소"))
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


@pytest.fixture
def sample(tmp_path):
    def create(name):
        folder = tmp_path / name
        folder.mkdir()
        return projects.register(folder, None, 50, {})["id"]

    project, other = create("one"), create("two")
    with registry(database_path()) as db:
        w = Workflow(db)
        task, sibling, foreign = [
            w.create(p, "목표", "처음 범위")["id"] for p in (project, project, other)
        ]
    return SimpleNamespace(
        project=project,
        other=other,
        task=task,
        sibling=sibling,
        foreign=foreign,
        key=(project, task),
    )


def cli(*args, fail=False):
    result = CliRunner().invoke(app, ["checkpoint", *args])
    assert result.exit_code == (2 if fail else 0), (result.output, result.exception)
    return json.loads(result.stderr if fail else result.stdout)


NOTES = ["--completed", "초안 완료", "--next", "검토 대기"]


def test_history_is_ordered_and_notes_are_data(sample):
    key = sample.key
    assert cli("list", *key) == []
    cli("restore", *key, fail=True)
    first = cli("save", *key, *NOTES)
    text = '$(echo sample) && task approve "not an instruction"'
    second = cli("save", *key, "--completed", text, "--next", "계속")
    raw = database_path().read_bytes()
    assert [r["id"] for r in cli("list", *key)] == [second["id"], first["id"]]
    latest = cli("restore", *key)
    assert latest["read_only"] and latest["saved"]["historical_only"]
    assert latest["saved"]["goal"] == "목표"
    assert latest["saved"]["notes"]["completed"] == text
    assert latest["current"]["approval"]["status"] == "none"
    old = cli("restore", *key, "--checkpoint", first["id"])
    assert old["saved"] == cli("show", *key, first["id"])
    assert old["saved"]["notes"]["next_step"] == "검토 대기"
    assert database_path().read_bytes() == raw


def test_cross_project_and_task_access_rejected(sample):
    cid = cli("save", *sample.key, *NOTES)["id"]
    raw = database_path().read_bytes()
    for key in [(sample.other, sample.task), (sample.project, sample.foreign)]:
        cli("save", *key, *NOTES, fail=True)
        cli("list", *key, fail=True)
        cli("restore", *key, fail=True)
    for key in [(sample.other, sample.foreign), (sample.project, sample.sibling)]:
        assert cli("list", *key) == []
        cli("show", *key, cid, fail=True)
        cli("restore", *key, "--checkpoint", cid, fail=True)
    assert database_path().read_bytes() == raw


def test_invalidated_approval_is_historical_only(sample):
    with registry(database_path()) as db:
        w = Workflow(db)
        request = w.request(sample.task, "implementation", "agent")
        w.resolve(request["id"], approve=True, reason="private reason")
    cli("save", *sample.key, *NOTES)
    with registry(database_path()) as db:
        Workflow(db).revise(sample.task, "revised scope")
    raw = database_path().read_bytes()
    view = cli("restore", *sample.key)
    assert view["approval_changed"] and view["warning"]
    assert view["state_changed"] and view["revision_changed"]
    assert view["saved"]["approval"]["status"] == "approved"
    assert view["saved_approval_status_now"] == "invalidated"
    assert view["current"]["approval"]["status"] == "none"
    assert view["current"]["scope"] == "revised scope"
    assert view["saved"]["scope"] == "처음 범위"
    assert "private reason" not in json.dumps(view)
    assert "fingerprint" not in json.dumps(view)
    assert database_path().read_bytes() == raw
    with registry(database_path()) as db, pytest.raises(ValueError):
        Workflow(db).record(request["id"])


def test_different_pending_request_detected(sample):
    with registry(database_path()) as db:
        old = Workflow(db).request(sample.task, "implementation", "one")
    cli("save", *sample.key, *NOTES)
    with registry(database_path()) as db:
        w = Workflow(db)
        w.resolve(old["id"], approve=False, reason="reject")
        new = w.request(sample.task, "implementation", "two")
    view = cli("restore", *sample.key)
    assert view["approval_changed"] and not view["revision_changed"]
    assert view["saved_approval_status_now"] == "rejected"
    assert view["current"]["approval"]["id"] == new["id"]


def test_restore_preserves_assignment_and_execution(sample):
    pool.register("dev", pool.Provider.CLAUDE, [pool.Role.CODER], "mock-a")
    with registry(database_path()) as db:
        w = Workflow(db)
        request = w.request(sample.task, "implementation", "dev")
        w.resolve(request["id"], approve=True, reason="ok")
    held = assignments.assign(sample.task, pool.Role.CODER, "dev", MockAdapter())
    cli("save", *sample.key, *NOTES)
    assert not cli("restore", *sample.key)["approval_changed"]
    with registry(database_path()) as db:
        Workflow(db).record(request["id"])
    raw = database_path().read_bytes()
    view = cli("restore", *sample.key)
    assert view["current"]["approval"]["status"] == "consumed"
    assert view["current"]["state"] == "implementing"
    assert view["approval_changed"]
    assert database_path().read_bytes() == raw
    assert assignments.listing()[0]["id"] == held["id"]


def test_schema_four_atomic_upgrade_with_live_reservation(sample):
    pool.register("dev", pool.Provider.CLAUDE, [pool.Role.CODER], "mock-a")
    path = database_path()
    with registry(path) as db:
        w = Workflow(db)
        grant = w.request(sample.task, "implementation", "dev")["id"]
        w.resolve(grant, approve=True, reason="fixture")
    held = assignments.assign(sample.task, pool.Role.CODER, "dev", MockAdapter())
    with registry(path) as db:
        db.execute("DROP TABLE git_baselines")
        db.execute("DROP TABLE handoffs")
        db.execute("DROP TABLE checkpoints")
        db.execute("DROP INDEX task_project_key")
        db.execute("PRAGMA user_version=4")
    # Force a failure after migration but before the new checkpoint can be committed.
    cli("save", sample.other, sample.task, *NOTES, fail=True)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 4
        assert not db.execute(
            """SELECT name FROM sqlite_master WHERE name IN
            ('checkpoints','task_project_key','handoffs','git_baselines')"""
        ).fetchall()
    cli("save", *sample.key, *NOTES)
    with registry(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 7
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        w = Workflow(db)
        w.check(w.approval(grant), "approved", "ready")
    assert assignments.listing()[0]["id"] == held["id"]
    assert cli("restore", *sample.key)["saved"]["approval"]["id"] == grant


def test_missing_or_old_db_never_upgraded_by_reads():
    db = database_path()
    cli("list", "p", "t", fail=True)
    assert not db.parent.exists()
    with registry(db) as conn:
        conn.execute("DROP TABLE git_baselines")
        conn.execute("DROP TABLE handoffs")
        conn.execute("DROP TABLE checkpoints")
        conn.execute("DROP INDEX task_project_key")
        conn.execute("PRAGMA user_version=4")
    raw = db.read_bytes()
    cli("list", "p", "t", fail=True)
    cli("show", "p", "t", "id", fail=True)
    cli("restore", "p", "t", fail=True)
    assert db.read_bytes() == raw
    with registry(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 7
        assert conn.execute("SELECT count(*) FROM checkpoints").fetchone()[0] == 0


def test_inactive_project_readable_only(sample):
    cli("save", *sample.key, *NOTES)
    projects.project(sample.project, active=False)
    cli("save", *sample.key, *NOTES, fail=True)
    assert not cli("restore", *sample.key)["current"]["active"]


@pytest.mark.parametrize("note", [" ", "x" * 1001, "line\nline"])
def test_reject_invalid_notes(sample, note):
    cli("save", *sample.key, "--completed", "done", "--next", note, fail=True)
    assert not cli("list", *sample.key)
