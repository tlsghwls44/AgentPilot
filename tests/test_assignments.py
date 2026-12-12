import json
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest
from typer.testing import CliRunner

from agentpilot import assignments, pool_cli, projects
from agentpilot.agents import Availability, Quota
from agentpilot.cli import app
from agentpilot.herdr import HerdrError
from agentpilot.mock import MockAdapter
from agentpilot.pool import Role
from agentpilot.storage import database_path, read_registry, registry


def run(*args, denied=False):
    result = CliRunner().invoke(app, list(args))
    if denied:
        assert result.exit_code == 2, result.output
        return result.stderr
    assert result.exit_code == 0, (result.output, result.exception)
    return json.loads(result.stdout)


@pytest.fixture
def reader(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("external command"))
    rows = tuple(
        replace(row, state=Availability.IDLE, quota=Quota.AVAILABLE)
        for row in MockAdapter().list_agents()
    )
    mock = MockAdapter(rows)
    monkeypatch.setattr(pool_cli, "HerdrAdapter", lambda: mock)
    for name, row in zip(["alice", "bob", "carol"], rows, strict=True):
        run(
            "pool",
            "add",
            name,
            row.provider,
            "--alias",
            row.name,
            "--role",
            "coder",
            "--role",
            "reviewer",
            "--role",
            "pm",
        )
    return mock


@pytest.fixture
def project_id(reader, tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    return projects.register(folder, None, 40, {})["id"]


def draft(project):
    return run("task", "create", project, "title", "scope")["id"]


def reserve(task, role, agent, **kwargs):
    return run("pool", "assign", task, role, agent, **kwargs)


def release(row):
    return run("pool", "release", row["id"])


def approve(key, agent):
    request = run("task", "request", key, "implementation", agent)
    run("task", "approve", request["id"], request["fingerprint"], "confirmed")
    return request["id"]


def implement(key, agent, artifact):
    approval = approve(key, agent)
    row = reserve(key, "coder", agent)
    run("task", "record", approval)
    run("task", "submit", key, artifact)
    release(row)


def test_cli_record_and_review_enforce_assignment(project_id):
    key = draft(project_id)
    reserve(key, "coder", "alice", denied=True)
    reserve(key, "reviewer", "bob", denied=True)
    pending = run("task", "request", key, "implementation", "alice")
    reserve(key, "coder", "alice", denied=True)
    run("task", "reject", pending["id"], "revise")
    reserve(key, "coder", "alice", denied=True)
    approval = approve(key, "alice")
    reserve(key, "coder", "bob", denied=True)
    run("task", "record", approval, denied=True)
    row = reserve(key, "coder", "alice")
    assert run("task", "show", key)["state"] == "ready"
    assert run("pool", "list", "--source", "mock")["agents"][0]["availability"] == "assigned"
    release(row)
    run("task", "record", approval, denied=True)
    row = reserve(key, "coder", "alice")
    assert run("task", "record", approval)["state"] == "implementing"
    release(row)
    run("task", "submit", key, "v1", denied=True)
    reserve(key, "coder", "bob", denied=True)
    row = reserve(key, "coder", "alice")
    run("task", "submit", key, "v1")
    release(row)
    reserve(key, "reviewer", "alice", denied=True)
    reviewer = reserve(key, "reviewer", "bob")
    for other in ("alice", "carol", "unregistered"):
        run("task", "review", key, other, "v1", "pass", "ok", denied=True)
    run("task", "review", key, "bob", "wrong", "pass", "ok", denied=True)
    run("task", "review", key, "bob", "v1", "pass", "ok")
    release(reviewer)
    assert run("task", "finish", key)["state"] == "completed"
    assert run("pool", "assignments") == []
    history = run("pool", "assignments", "--task", key, "--history")
    assert len(history) == 4 and all(r["released_at"] for r in history)
    events = run("task", "audit", project_id)
    for event in ("assigned", "released"):
        assert sum(row["event"] == event for row in events) == 4


def test_all_implementers_excluded_across_rework(project_id):
    key = draft(project_id)
    implement(key, "alice", "v1")
    reviewer = reserve(key, "reviewer", "carol")
    run("task", "review", key, "carol", "v1", "rework", "fix")
    release(reviewer)
    implement(key, "bob", "v2")
    for actor in ("alice", "bob"):
        assert "contributor" in reserve(key, "reviewer", actor, denied=True)
    reserve(key, "reviewer", "carol")


def test_project_policy_and_revision(project_id):
    key = draft(project_id)
    projects.project(project_id, settings={"roles": {"coder": "alice"}})
    reserve(key, "pm", "alice", denied=True)
    approval = approve(key, "bob")
    assert "Project" in reserve(key, "coder", "bob", denied=True)
    run("task", "record", approval, denied=True)
    run("task", "revise", key, "next")
    first = approve(key, "alice")
    coder = reserve(key, "coder", "alice")
    run("task", "revise", key, "changed")
    run("task", "record", first, denied=True)
    second = approve(key, "alice")
    run("task", "record", second, denied=True)
    release(coder)
    reserve(key, "coder", "alice")
    run("task", "record", second)
    run("task", "submit", key, "v1")
    reserve(key, "reviewer", "bob", denied=True)


def test_release_after_deactivation_and_stale_release(project_id):
    key = draft(project_id)
    row = reserve(key, "pm", "alice")
    projects.project(project_id, active=False)
    reserve(key, "pm", "bob", denied=True)
    release(row)
    projects.project(project_id, active=True)
    current = reserve(key, "pm", "alice")
    run("pool", "release", row["id"], denied=True)
    assert run("pool", "assignments")[0]["id"] == current["id"]


@pytest.mark.parametrize("same_agent", [True, False])
def test_concurrent_reservations(project_id, reader, tmp_path, same_agent):
    folder = tmp_path / "second"
    folder.mkdir()
    other = projects.register(folder, None, 5, {})["id"]
    one, two = draft(project_id), draft(other)
    requests = [(one, "alice"), (two, "alice") if same_agent else (one, "bob")]
    barrier = Barrier(2)

    def attempt(pair):
        task, agent = pair
        barrier.wait(timeout=10)
        try:
            return assignments.assign(task, Role.PM, agent, reader)
        except ValueError as exc:
            assert "already assigned" in str(exc)
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, requests))
    assert sum(bool(r) for r in results) == len(assignments.listing()) == 1
    release(next(r for r in results if r))
    assert reserve(two, "pm", "alice")["task_id"] == two


def test_unknown_or_unavailable_never_reserved(project_id, reader, monkeypatch):
    key = draft(project_id)
    first = reader.agents[0]
    for rows in [
        (),
        (first, first),
        (replace(first, state=Availability.UNKNOWN),),
        (replace(first, interactive_ready=None),),
        (replace(first, provider=None),),
        (replace(first, state=Availability.WORKING),),
        (replace(first, quota=Quota.EXHAUSTED),),
    ]:
        with pytest.raises(ValueError, match="Unavailable"):
            assignments.assign(key, Role.PM, "alice", MockAdapter(rows))

    def fail():
        raise HerdrError("timeout")

    monkeypatch.setattr(pool_cli, "HerdrAdapter", fail)
    assert "timeout" in reserve(key, "pm", "alice", denied=True)
    assert assignments.listing() == []


def test_schema_upgrade_and_rollback(project_id, reader):
    key = draft(project_id)
    with registry(database_path()) as db:
        db.execute("DROP TABLE git_baselines")
        db.execute("DROP TABLE handoffs")
        db.execute("DROP TABLE checkpoints")
        db.execute("DROP INDEX task_project_key")
        db.execute("DROP TABLE role_assignments")
        db.execute("PRAGMA user_version=3")
    with registry(database_path()) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 7
        db.execute("""CREATE TRIGGER reject_audit BEFORE INSERT ON audit_events
                      BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        assignments.assign(key, Role.PM, "alice", reader)
    assert assignments.listing() == []


def test_agent_role_and_wrong_gate(project_id):
    key = draft(project_id)
    run("pool", "add", "specialist", "agy", "--role", "reviewer")
    assert "Agent role" in reserve(key, "pm", "specialist", denied=True)
    projects.project(project_id, settings={"git_policy": "write"})
    implement(key, "alice", "v1")
    reviewer = reserve(key, "reviewer", "bob")
    run("task", "review", key, "bob", "v1", "pass", "ok")
    release(reviewer)
    req = run("task", "request", key, "commit", "alice")
    run("task", "approve", req["id"], req["fingerprint"], "ok")
    reserve(key, "coder", "alice", denied=True)
    assert run("task", "record", req["id"])["state"] == "committed"


def test_reservation_without_implementation_is_not_contribution(project_id):
    key = draft(project_id)
    approve(key, "alice")
    release(reserve(key, "coder", "alice"))
    run("task", "revise", key, "new scope")
    implement(key, "bob", "v2")
    reviewer = reserve(key, "reviewer", "alice")
    release(reviewer)
    run("task", "review", key, "alice", "v2", "pass", "released", denied=True)
    assert run("task", "show", key)["state"] == "waiting_review"


def preview(key, role="pm", source="herdr"):
    return run("pool", "recommend", key, role, "--source", source)


def reasons(result):
    return {r["id"]: r["reasons"] for r in result["excluded"]}


def ids(result):
    return [r["id"] for r in result["recommended"]]


def test_preview_order_and_priority(project_id, reader, monkeypatch):
    key = draft(project_id)
    a, b, c = reader.agents
    rows = (c, b, replace(a, quota=Quota.UNKNOWN))
    monkeypatch.setattr(pool_cli, "HerdrAdapter", lambda: MockAdapter(rows))
    ordered = preview(key)
    assert ids(ordered) == ["bob", "carol", "alice"]
    assert "rechecks" in ordered["notice"]
    assert all("Idle and input ready" in r["reasons"] for r in ordered["recommended"])
    projects.project(project_id, priority=100)
    monkeypatch.setattr(pool_cli, "HerdrAdapter", lambda: MockAdapter(rows[::-1]))
    assert preview(key) == ordered


def test_preview_does_not_consume_or_mutate(project_id):
    key = draft(project_id)
    assert not ids(preview(key, "coder"))
    approval = approve(key, "alice")
    db = database_path()
    before = db.read_bytes()
    result = preview(key, "coder")
    assert ids(result) == ["alice"]
    assert "approval" in reasons(result)["bob"][0]
    assert db.read_bytes() == before
    with read_registry(db) as conn, pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("UPDATE tasks SET title='forbidden'")
    assert not assignments.listing()
    assert run("task", "show", key)["state"] == "ready"
    assert run("task", "approvals", project_id)[0]["status"] == "approved"
    assert run("task", "audit", project_id)[-1]["event"] == "approved"
    run("task", "revise", key, "updated")
    assert not ids(preview(key, "coder"))
    reserve(key, "coder", "alice", denied=True)
    run("task", "record", approval, denied=True)


def test_preview_no_db_or_migration(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "absent"))
    db = database_path()
    run("pool", "recommend", "missing", "pm", denied=True)
    assert not db.parent.exists()
    with registry(db) as conn:
        conn.execute("PRAGMA user_version=3")
    before = db.read_bytes()
    assert "schema" in run("pool", "recommend", "missing", "pm", denied=True)
    assert db.read_bytes() == before


def test_preview_occupancy_and_revalidation(project_id):
    one, two = draft(project_id), draft(project_id)
    assert "bob" in ids(preview(one))
    held = reserve(two, "pm", "bob")
    assert "Agent already assigned" in reasons(preview(one))["bob"]
    assert "Task role already assigned" in reasons(preview(two))["alice"]
    assert not ids(preview(two))
    reserve(one, "pm", "bob", denied=True)
    release(held)
    assert "bob" in ids(preview(one))


def test_preview_reviewer_history(project_id):
    key = draft(project_id)
    implement(key, "alice", "first")
    reviewer = reserve(key, "reviewer", "carol")
    run("task", "review", key, "carol", "first", "rework", "fix")
    release(reviewer)
    implement(key, "bob", "second")
    result = preview(key, "reviewer")
    assert ids(result) == ["carol"]
    for actor in ("alice", "bob"):
        assert "contributor" in reasons(result)[actor][0]
        reserve(key, "reviewer", actor, denied=True)


def test_preview_project_and_agent_roles(project_id):
    key = draft(project_id)
    run("pool", "add", "specialist", "agy", "--role", "reviewer")
    assert "Agent role not allowed" in reasons(preview(key))["specialist"]
    projects.project(project_id, settings={"roles": {"pm": "bob"}})
    result = preview(key)
    assert ids(result) == ["bob"]
    assert "Project role not allowed" in reasons(result)["alice"]
    projects.project(project_id, active=False)
    assert not ids(preview(key))


def test_preview_uncertainty_and_errors(project_id, reader, monkeypatch):
    key = draft(project_id)
    assert not ids(preview(key, source="offline"))
    a, b, c = reader.agents
    rows = (replace(a, state=Availability.UNKNOWN), b, b, replace(c, interactive_ready=None))
    monkeypatch.setattr(pool_cli, "HerdrAdapter", lambda: MockAdapter(rows))
    result = preview(key)
    assert not ids(result)
    assert reasons(result) == {
        "alice": ["Unavailable: unknown"],
        "bob": ["Unavailable: ambiguous"],
        "carol": ["Unavailable: readiness_unknown"],
    }
    mock = preview(key, source="mock")
    assert "Unavailable: exhausted" in reasons(mock)["carol"]
    assert "Unavailable: working" in reasons(mock)["bob"]
    assert "mock-a" not in json.dumps(mock)

    def offline():
        raise HerdrError("timeout")

    monkeypatch.setattr(pool_cli, "HerdrAdapter", offline)
    failed = preview(key)
    assert not ids(failed) and failed["error"] == "timeout"
    assert "Unavailable: disconnected" in reasons(failed)["bob"]
