"""Fresh CLI processes, synthetic session memory and a disposable local registry."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from agentpilot import assignments, checkpoints, handoffs, pool, projects
from agentpilot.mock import MockAdapter
from agentpilot.storage import database_path, read_registry, registry
from agentpilot.workflow import Workflow


@pytest.fixture
def command(tmp_path, monkeypatch):
    root = tmp_path / "새 세션"
    root.mkdir()
    local = root / "local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.chdir(root)
    env = {k: os.environ[k] for k in ("SYSTEMROOT",) if k in os.environ}
    env.update(LOCALAPPDATA=str(local), PATH="", TEMP=str(root), TMP=str(root), PYTHONUTF8="1")
    if os.environ.get("AGENTPILOT_TEST_EXE") == "1":
        exe = root / "AgentPilot.exe"
        shutil.copyfile(Path(__file__).resolve().parents[1] / "dist" / exe.name, exe)
        entry = [exe]
    elif os.name == "nt":
        entry = [Path(sys.executable).with_name("agentpilot.exe")]
    else:
        entry = [sys.executable, "-IB", "-m", "agentpilot"]

    def invoke(*args, denied=False):
        # No shell or inherited input. Every invocation exits before the next starts.
        result = subprocess.run(
            [*entry, *args],
            env=env,
            cwd=root,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
            check=False,
        )
        assert result.returncode == (2 if denied else 0)
        if denied:
            assert not result.stdout
            return
        return json.loads(result.stdout)

    return invoke


def assignment_state():
    with read_registry(database_path()) as db:
        return [
            tuple(row) for row in db.execute("SELECT * FROM role_assignments ORDER BY rowid")
        ]


@pytest.fixture
def prepared_task(command, tmp_path):
    folder = tmp_path / "isolated"
    folder.mkdir()
    project = projects.register(folder, None, 50, {})["id"]
    pool.register("dev", pool.Provider.CLAUDE, [pool.Role.CODER], "mock-a")
    with registry(database_path()) as db:
        w = Workflow(db)
        task = w.create(project, "target", "scope")["id"]
        grant = w.request(task, "implementation", "dev")["id"]
        w.resolve(grant, approve=True, reason="fixture")
    held = assignments.assign(task, pool.Role.CODER, "dev", MockAdapter())
    with registry(database_path()) as db:
        Workflow(db).record(grant)
    key = project, task
    cp = checkpoints.save(*key, "done", "next")
    return key, cp["id"], held


def test_quota_cli(command, prepared_task):
    key, cp, held = prepared_task
    pool.register("spare", pool.Provider.CODEX, [pool.Role.CODER], "mock-b")
    args = "pool", "handoff-plan", *key, cp
    before = database_path().read_bytes(), assignment_state()
    offline = command(*args)
    assert offline["quota"] == "unknown" and offline["observation"] == "not_checked"
    assert not offline["candidates"]
    failure = command(*args, "--source", "mock-failure")
    assert failure["quota"] == "unknown" and failure["observation"] == "observation_failed"
    assert not failure["candidates"]
    result = command(*args, "--source", "mock")
    assert result["assignment_id"] == held["id"]
    assert result["quota"] == "exhausted" and result["simulated"]
    assert result["decision"] == "manual_review_only"
    assert [r["id"] for r in result["candidates"]] == ["spare"]
    assert not result["transfer_authorized"] and not result["execution_authorized"]
    command(*args, "--source", "herdr", denied=True)
    assert before == (database_path().read_bytes(), assignment_state())


def test_inspect_cli(command, prepared_task):
    key, _, held = prepared_task
    _, task = key
    before = database_path().read_bytes(), assignment_state()
    args = "recovery", "inspect", *key
    assert command(*args)["observation"] == "not_checked"
    report = command(*args, "--source", "mock")
    assert report["assignment_id"] == held["id"]
    assert report["reasons"] == ["agent_idle_does_not_prove_exit"]
    assert report["decision"] == "user_confirmation_required"
    assert report["read_only"] and not report["execution_authorized"]
    command("recovery", "inspect", "other", task, denied=True)
    assert before == (database_path().read_bytes(), assignment_state())


def test_restart_and_context_loss(command, tmp_path):
    project_ids = []
    for name in ("one", "two"):
        folder = tmp_path / name
        folder.mkdir()
        project_ids.append(projects.register(folder, None, 50, {})["id"])
    project, other = project_ids
    pool.register("dev", pool.Provider.CLAUDE, [pool.Role.CODER, pool.Role.PM], "mock-a")
    with registry(database_path()) as db:
        w = Workflow(db)
        task = w.create(project, "복원 대상", "기존 범위")["id"]
        sibling = w.create(project, "sibling", "unrelated")["id"]
        foreign = w.create(other, "foreign", "unrelated")["id"]
        grant = w.request(task, "implementation", "dev")["id"]
        w.resolve(grant, approve=True, reason="fixture")
    key = (project, task)
    cp = command("checkpoint", "save", *key, "--completed", "초안 완료", "--next", "검증")
    fields = {"pm": "decision", "coder": "changes", "reviewer": "review_request"}
    for role, field in fields.items():
        command(
            "handoff",
            "create",
            *key,
            cp["id"],
            role,
            "--" + field.replace("_", "-"),
            "summary-" + role,
        )
    # More recent records for other tasks must never win the latest lookup.
    for pair in ((project, sibling), (other, foreign)):
        cid = checkpoints.save(*pair, "unrelated", "unrelated")["id"]
        handoffs.create(*pair, cid, pool.Role.PM, decision="unrelated")

    previous = command("checkpoint", "restore", *key)
    assert previous["current"]["approval"]["status"] == "approved"
    command("task", "revise", task, "새 범위")
    held = assignments.assign(task, pool.Role.PM, "dev", MockAdapter())
    with registry(database_path()) as db:
        pending = Workflow(db).request(task, "implementation", "dev")["id"]
    before = database_path().read_bytes()
    reservations = assignment_state()
    assert len(reservations) == 1 and reservations[0][0] == held["id"]

    # Model lost memory only. No provider session or real clear/compact operation.
    for event, role in (("clear", "pm"), ("compact", "coder"), ("new", "reviewer")):
        memory = dict(previous)
        if event == "clear":
            memory.clear()
        elif event == "compact":
            memory = {"goal": previous["saved"]["goal"]}  # Partial summary, no approval.
        else:
            memory = {}
        assert "current" not in memory and "saved" not in memory
        # Rehydrate using only the selected project and task, never cached snapshot IDs.
        memory["context"] = command("checkpoint", "restore", *key)
        context = memory["context"]
        assert context["saved"]["goal"] == "복원 대상"
        assert context["saved"]["notes"] == {"completed": "초안 완료", "next_step": "검증"}
        assert context["saved"]["id"] == cp["id"]
        assert context["saved"]["approval"]["status"] == "approved"
        assert context["current"]["scope"] == "새 범위"
        assert context["current"]["approval"]["id"] == pending
        assert context["current"]["approval"]["status"] == "pending"
        history = command("handoff", "list", *key)
        assert len(history) == len(fields)
        item = next(r for r in history if r["role"] == role)
        memory["handoff"] = command("handoff", "show", *key, item["id"])
        view = memory["handoff"]
        assert view["role"] == role and view["checkpoint"]["id"] == cp["id"]
        assert view["user_notes"]["role_focus"][fields[role]] == "summary-" + role
        assert view["current"]["pending_request"]["id"] == pending
        assert view["current"]["implementation_approval_record"] is None
        for result in (context, view):
            assert result["read_only"] and result["warning"]
            assert result["revision_changed"] and result["approval_changed"]
            assert result["saved_approval_status_now"] == "invalidated"
            assert "unrelated" not in json.dumps(result)
        assert database_path().read_bytes() == before

    for wrong in ((other, task), (project, sibling), (other, foreign)):
        command("checkpoint", "restore", *wrong, "--checkpoint", cp["id"], denied=True)
        command("handoff", "show", *wrong, item["id"], denied=True)
    assert assignment_state() == reservations
    assert database_path().read_bytes() == before
    command("task", "record", grant, denied=True)
    assert database_path().read_bytes() == before
