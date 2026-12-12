from dataclasses import replace
from time import monotonic

import pytest

from agentpilot import assignments, checkpoints, pool, projects
from agentpilot.agents import Availability
from agentpilot.herdr import HerdrError
from agentpilot.mock import MockAdapter
from agentpilot.recovery import RunIdentity, RunObservation, inspect_task
from agentpilot.storage import database_path, registry
from agentpilot.workflow import Workflow


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    folder = tmp_path / "sample"
    folder.mkdir()
    project = projects.register(folder, None, 50, {})["id"]
    pool.register("dev", pool.Provider.CLAUDE, [pool.Role.CODER], "mock-a")
    with registry(database_path()) as db:
        w = Workflow(db)
        task = w.create(project, "goal", "scope")["id"]
        grant = w.request(task, "implementation", "dev")["id"]
        w.resolve(grant, approve=True, reason="fixture")
    held = assignments.assign(task, pool.Role.CODER, "dev", MockAdapter())
    with registry(database_path()) as db:
        Workflow(db).record(grant)
    cp = checkpoints.save(project, task, "private-note", "next")["id"]
    return RunIdentity(project, task, 1, "dev", held["id"], grant, cp)


def inspect(run, reader, decision="user_confirmation_required"):
    before = database_path().read_bytes()
    report = inspect_task(run.project_id, run.task_id, reader)
    assert database_path().read_bytes() == before
    assert report["read_only"] and not report["execution_authorized"]
    assert report["decision"] == decision
    assert "private-note" not in str(report)
    return report


def stopped(run):
    return RunObservation(run, "interrupted", monotonic())


def test_matched_execution(run):
    report = inspect(run, lambda: stopped(run), "manual_resume_review")
    assert report["observation"] == "interrupted"
    active = inspect(run, lambda: RunObservation(run, "running", monotonic()), "do_not_resume")
    assert active["observation"] == "running"
    assert (
        inspect(run, lambda: RunObservation(run, "interrupted", -1))["observation"]
        == "inconclusive"
    )


@pytest.mark.parametrize("field", RunIdentity.__annotations__.keys())
def test_wrong_identity(run, field):
    wrong = replace(run, **{field: 2 if field == "revision" else "other"})
    assert inspect(run, lambda: stopped(wrong))["observation"] == "ambiguous"


@pytest.mark.parametrize("state", list(Availability))
def test_inventory_cannot_establish_interruption(run, state):
    agent = replace(MockAdapter().agents[0], state=state)
    report = inspect(run, lambda: (agent,))
    assert report["observation"] == (
        "agent_working" if state == Availability.WORKING else "inconclusive"
    )


def test_uncertainty(run):
    agent = MockAdapter().agents[0]
    for rows in (None, ()):
        assert inspect(run, lambda rows=rows: rows)["observation"] == "no_evidence"
    for rows in ((agent, agent), (replace(agent, provider="codex"),)):
        assert inspect(run, lambda rows=rows: rows)["observation"] == "ambiguous"


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (NotImplementedError(), "unsupported"),
        (HerdrError("unsupported_schema"), "unsupported"),
        (HerdrError("timeout"), "failed"),
        (PermissionError("private-note"), "failed"),
    ],
)
def test_failed_observation(run, error, status):
    def read():
        raise error

    assert inspect(run, read)["observation"] == status


@pytest.mark.parametrize(
    ("sql", "risk"),
    [
        ("UPDATE approvals SET status='invalidated'", "invalid_implementation_approval"),
        ("UPDATE approvals SET fingerprint='stale'", "stale_approval"),
        ("UPDATE role_assignments SET revision=2", "assignment_mismatch"),
        ("DELETE FROM checkpoints", "missing_checkpoint"),
        ("UPDATE checkpoints SET revision=2", "stale_checkpoint"),
    ],
)
def test_invalid_local_evidence(run, sql, risk):
    with registry(database_path()) as db:
        db.execute(sql)
    assert risk in inspect(run, lambda: stopped(run))["reasons"]


def test_reassigned_same_coder(run):
    assignments.release(run.assignment_id)
    assert "missing_assignment" in inspect(run, lambda: stopped(run))["reasons"]
    new = assignments.assign(run.task_id, pool.Role.CODER, "dev", MockAdapter())
    current = replace(run, assignment_id=new["id"])
    assert "assignment_not_bound_to_start" in inspect(run, lambda: stopped(current))["reasons"]


def test_revision_during_observation(run):
    def change():
        with registry(database_path()) as db:
            Workflow(db).revise(run.task_id, "new scope")
        return stopped(run)

    report = inspect_task(run.project_id, run.task_id, change)
    assert report["decision"] == "user_confirmation_required"
    assert {"stale_checkpoint", "missing_approval", "not_implementing"} <= set(
        report["reasons"]
    )
    assert report["approval_status"] is None


def test_scope_checked_before_observation(run):
    with pytest.raises(ValueError):
        inspect_task("other", run.task_id, lambda: pytest.fail("unexpected observation"))
