"""Offline GitHub contract. No provider or actual repository required."""

import json
import socket
import subprocess
import webbrowser
from dataclasses import replace

import pytest
from typer.testing import CliRunner

from agentpilot import github, projects
from agentpilot.cli import app
from agentpilot.storage import database_path, registry
from agentpilot.workflow import Workflow

TARGET = github.Target("sample/agentpilot", "feature/demo", "a" * 40, pr=17)
ARGS = (TARGET.repo, TARGET.head, TARGET.sha, "--pr", "17")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected external access")

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(webbrowser, "open", forbidden)


def cli(*args, denied=False):
    result = CliRunner().invoke(app, ["github", *args])
    assert result.exit_code == (2 if denied else 0), result.exception
    assert "private-note" not in result.output
    if denied:
        return
    report = json.loads(result.stdout)
    assert report["live_status"] == "unknown" and not report["remote_verified"]
    assert report["read_only"] and not report["remote_actions_allowed"]
    return report


@pytest.mark.parametrize(
    ("source", "state", "issue"),
    [
        ("offline", "unknown", "not_checked"),
        ("mock-error", "unknown", "observation_failed"),
        ("mock", "passed", None),
        ("mock-failed", "failed", "check_failed"),
        ("mock-pending", "pending", "check_pending"),
        ("mock-public", "unknown", "not_private"),
        ("mock-stale", "unknown", "stale_response"),
        ("mock-missing", "unknown", "required_check_missing"),
    ],
)
def test_observation(source, state, issue):
    report = cli("inspect", *ARGS, "--source", source)
    assert report["simulated"] == (source != "offline")
    assert report["evidence"]["ci"] == state
    if issue:
        assert issue in report["evidence"]["issues"]
    assert not database_path().exists()


@pytest.mark.parametrize(
    "repo",
    [
        "https://private-note.invalid/a/b",
        "owner/name.git",
        "owner/@name",
        "owner/..",
        "x/a/b",
        "x:private-note/a",
    ],
)
def test_reject_url_or_invalid_identifier(repo):
    cli("inspect", repo, *ARGS[1:], denied=True)


@pytest.mark.parametrize(
    "change",
    [
        {"repo": "other/agentpilot"},
        {"repo": "sample/other"},
        {"head": "feature/other"},
        {"sha": "b" * 40},
        {"base": "other"},
        {"pr": 18},
        {"pr": None},
    ],
)
def test_mismatch(change):
    result = github.inspect(replace(TARGET, **change), "mock")
    assert result["evidence"]["ci"] == "unknown" and result["evidence"]["issues"]


def test_no_live_adapter_or_write_commands():
    for name in ("push", "merge", "create", "login"):
        cli(name, denied=True)
    cli("inspect", *ARGS, "--source", "live", denied=True)
    cli("inspect", TARGET.repo, "main", TARGET.sha, denied=True)
    cli("inspect", TARGET.repo, TARGET.head, "a" * 7, denied=True)
    cli("inspect", *ARGS, "--pr", "0", denied=True)
    assert not database_path().exists()


def test_ambiguous_or_incomplete_checks():
    snap = github.fixture("mock")
    a, b = snap.checks
    for checks in (
        (),
        None,
        (a, b, b),
        (a, replace(b, repo="wrong/name")),
        (a, replace(b, sha="b" * 40)),
        (a, replace(b, conclusion="skipped")),
        (a, replace(b, conclusion=None)),
        (a, replace(b, status="in_progress")),
    ):
        assert github.evaluate(TARGET, replace(snap, checks=checks))["ci"] == "unknown"
    assert github.evaluate(TARGET, replace(snap, private=None))["repository"] == "unknown"
    assert (
        "write_not_confirmed" in github.evaluate(TARGET, replace(snap, writable=None))["issues"]
    )
    for state in ("draft", "closed", "merged", "unavailable"):
        assert github.evaluate(TARGET, replace(snap, pr_state=state))["issues"]


def gate(w, task, action, target, *, oid=None):
    req = w.request(task, action, target)
    w.resolve(req["id"], approve=True, reason="synthetic")
    w.record(req["id"], local_commit=oid)


def setup_task(path, *, remote=True, recorded=True):
    path.mkdir()
    settings = {"git_policy": "write", "workflow": "remote" if remote else "local"}
    project = projects.register(path, None, 50, settings)["id"]
    with registry(database_path()) as db:
        w = Workflow(db)
        task = w.create(project, "private-note", "scope")["id"]
        gate(w, task, "implementation", "dev")
        artifact = "local-git-v1:" + "b" * 64 if recorded else "manual"
        w.submit(task, artifact)
        w.review(task, "reviewer", artifact, passed=True, reason="fixture")
        # Seed a synthetic P08 audit event, never invoke Git.
        gate(w, task, "commit", artifact, oid=TARGET.sha if recorded else None)
    return project, task


def test_local_gates(tmp_path):
    key = setup_task(tmp_path / "fixture")

    def preview(stage, source="mock"):
        before = database_path().read_bytes()
        result = cli("plan", *key, *ARGS, "--source", source)
        assert before == database_path().read_bytes()
        assert result["next_gate"] == stage and result["decision"] == "blocked"
        assert "remote_execution_disabled" in result["blockers"]
        assert not result["approval_consumed"] and not result["local_refs_checked"]
        return result

    assert preview("push")["recorded_commit_matches"]
    with registry(database_path()) as db:
        gate(Workflow(db), key[1], "push", "simulated")
    assert "rule_out_existing_pr" in preview("pr")["blockers"]
    absent = cli("plan", *key, *ARGS[:3], "--source", "mock-no-pr")
    assert absent["evidence"]["pr"] == "absent" and absent["evidence"]["ci"] == "unknown"
    with registry(database_path()) as db:
        gate(Workflow(db), key[1], "pr", "simulated")
    assert "open_pr_and_passing_checks_required" in preview("merge", "mock-error")["blockers"]
    assert preview("merge")["evidence"]["ci"] == "passed"
    with registry(database_path()) as db:
        w = Workflow(db)
        request = w.request(key[1], "merge", "simulated")
        w.resolve(request["id"], approve=True, reason="fixture")
    assert "workflow_not_at_remote_gate" in preview(None)["blockers"]


def test_isolation_policy_and_provenance(tmp_path):
    one = setup_task(tmp_path / "one", remote=False)
    two = setup_task(tmp_path / "two", recorded=False)
    three = setup_task(tmp_path / "three")
    assert "remote_policy_disabled" in cli("plan", *one, *ARGS)["blockers"]
    assert not cli("plan", *two, *ARGS)["recorded_commit_matches"]
    assert not cli("plan", *three, TARGET.repo, TARGET.head, "c" * 40)[
        "recorded_commit_matches"
    ]
    cli("plan", one[0], two[1], *ARGS, denied=True)
    with registry(database_path()) as db:
        db.execute("UPDATE approvals SET fingerprint='bad' WHERE action='commit'")
    assert not cli("plan", *three, *ARGS)["recorded_commit_matches"]


def test_no_initialization_or_migration():
    cli("plan", "missing", "missing", *ARGS, denied=True)
    path = database_path()
    assert not path.exists()
    with registry(path) as db:
        db.execute("PRAGMA user_version=6")
    before = path.read_bytes()
    cli("plan", "missing", "missing", *ARGS, denied=True)
    assert before == path.read_bytes()
