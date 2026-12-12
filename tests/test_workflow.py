import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager

import pytest
from typer.testing import CliRunner

from agentpilot.cli import app
from agentpilot.projects import project, register
from agentpilot.storage import APP_ID, database_path, registry
from agentpilot.workflow import Workflow


@pytest.fixture
def pid(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    target = tmp_path / "source"
    target.mkdir()
    return register(target, None, 50, {})["id"]


@contextmanager
def session():
    with registry(database_path()) as conn:
        yield Workflow(conn)


def cli(*args, fail=False):
    result = CliRunner().invoke(app, ["task", *args])
    if fail:
        assert result.exit_code == 2, result.output
        return result.stderr
    assert result.exit_code == 0, (result.output, result.exception)
    return json.loads(result.stdout)


def test_cli_full_local_workflow(pid):
    decision = cli("decision", pid, "로컬 전용", "정책")
    assert cli("decisions", pid) == [decision]
    key = cli("create", pid, "테스트", "초안")["id"]
    cli("finish", key, fail=True)
    cli("submit", key, "abc", fail=True)
    request = cli("request", key, "implementation", "Coder")
    rid = request["id"]
    assert cli("approvals", pid) == [request]
    cli("record", rid, fail=True)
    cli("approve", rid, "wrong", "reason", fail=True)
    assert cli("approve", rid, request["fingerprint"], "OK")["status"] == "approved"
    assert cli("record", rid)["state"] == "implementing"
    cli("record", rid, fail=True)
    assert cli("submit", key, "sha256:example")["state"] == "waiting_review"
    cli("review", key, " CODER ", "sha256:example", "pass", "self", fail=True)
    cli("review", key, "other", "sha256:example", "typo", "x", fail=True)
    cli("review", key, "other", "old", "pass", "stale", fail=True)
    assert (
        cli("review", key, "other", "sha256:example", "pass", "checked")["state"] == "verified"
    )
    cli("request", key, "commit", "main", fail=True)
    done = cli("finish", key)
    assert done["state"] == "completed"
    assert cli("list", pid) == [done]
    cli("revise", key, "edit", fail=True)
    assert [r["event"] for r in cli("audit", pid)] == [
        "decision_recorded",
        "created",
        "requested",
        "approved",
        "recorded",
        "submitted",
        "reviewed",
        "finished",
    ]


def test_reject_and_invalidate(pid):
    key = cli("create", pid, "x", "v1")["id"]
    rid = cli("request", key, "implementation", "a")["id"]
    assert cli("reject", rid, "needs revision")["status"] == "rejected"
    assert cli("show", key)["state"] == "draft"
    request = cli("request", key, "implementation", "b")
    assert cli("revise", key, "v2")["revision"] == 2
    cli("approve", request["id"], request["fingerprint"], "stale", fail=True)
    assert cli("approvals", pid)[1]["status"] == "invalidated"


@pytest.mark.parametrize("change", ["scope", "policy", "deactivate"])
def test_grant_revocation(pid, change):
    with session() as w:
        key = w.create(pid, "t", "one")["id"]
        rid = w.request(key, "implementation", "agent")["id"]
        w.resolve(rid, approve=True, reason="ok")
    if change == "policy":
        project(pid, settings={"workflow": "local"})
    elif change == "deactivate":
        project(pid, active=False)
        cli("request", key, "implementation", "other", fail=True)
        project(pid, active=True)
    else:
        cli("revise", key, "two")
    cli("record", rid, fail=True)
    assert cli("show", key)["state"] == "draft"
    assert cli("approvals", pid)[0]["status"] == "invalidated"


def gate(w, key, action, target):
    approval = w.request(key, action, target)
    w.resolve(approval["id"], approve=True, reason="OK")
    return w.record(approval["id"])["state"]


def test_rework_and_remote_gates(pid):
    project(pid, settings={"workflow": "remote", "git_policy": "write"})
    with session() as w:
        key = w.create(pid, "x", "plan")["id"]
        gate(w, key, "implementation", "first")
        w.submit(key, "v1")
        assert w.review(key, "second", "v1", passed=False, reason="fix")["state"] == "draft"
        gate(w, key, "implementation", "second")
        w.submit(key, "v2")
        for actor in ("ＦＩＲＳＴ", "second"):
            with pytest.raises(ValueError, match="contributor"):
                w.review(key, actor, "v2", passed=True, reason="bad")
        w.review(key, "third", "v2", passed=True, reason="OK")
        with pytest.raises(ValueError):
            w.finish(key)
        with pytest.raises(ValueError):
            w.request(key, "push", "branch")
        assert gate(w, key, "commit", "v2") == "committed"
        assert gate(w, key, "push", "origin/feature@abc") == "pushed"
        assert gate(w, key, "pr", "feature to main") == "pr_open"
        assert gate(w, key, "merge", "PR1@abc") == "completed"


def test_race(pid):
    with session() as w:
        key = w.create(pid, "x", "plan")["id"]
        rid = w.request(key, "implementation", "coder")["id"]

    def vote(approve):
        try:
            with session() as w:
                return w.resolve(rid, approve=approve, reason="vote")
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(bool(r) for r in pool.map(vote, [True, False])) == 1
    assert len(cli("audit", pid)) == 3


def test_crash_rollback_and_restart(pid):
    key = cli("create", pid, "persistent", "scope")["id"]
    rid = cli("request", key, "implementation", "coder")["id"]
    script = """
import os,sys
from agentpilot.storage import database_path, registry
from agentpilot.workflow import Workflow
with registry(database_path()) as db:
    Workflow(db).resolve(sys.argv[1], approve=True, reason="never committed")
    os._exit(19)
"""
    result = subprocess.run([sys.executable, "-c", script, rid], timeout=20)
    assert result.returncode == 19
    assert cli("show", key)["state"] == "pending"
    assert cli("approvals", pid)[0]["status"] == "pending"
    assert len(cli("audit", pid)) == 2


def test_upgrade_from_v1(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    db = database_path()
    db.parent.mkdir(parents=True)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(f"PRAGMA application_id={APP_ID}")
        conn.execute("PRAGMA user_version=1")
        conn.execute("CREATE TABLE projects(id TEXT PRIMARY KEY, active INTEGER)")
        conn.execute("INSERT INTO projects VALUES('legacy',1)")
    assert cli("create", "legacy", "new", "scope")["project_id"] == "legacy"
    with registry(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
