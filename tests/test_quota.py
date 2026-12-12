import socket
import subprocess
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agentpilot import assignments, checkpoints, pool, projects, quota
from agentpilot.agents import Availability, Quota
from agentpilot.mock import MockAdapter, QuotaScenario
from agentpilot.storage import database_path, registry
from agentpilot.workflow import Workflow


@pytest.fixture
def case(tmp_path, monkeypatch, request):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected external call")

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    root = tmp_path / "sample"
    root.mkdir()
    p = projects.register(root, None, 50, getattr(request, "param", {}))["id"]
    pool.register("dev", pool.Provider.CLAUDE, [pool.Role.CODER], "mock-a")
    pool.register("spare", pool.Provider.CODEX, [pool.Role.CODER, pool.Role.PM], "mock-b")
    with registry(database_path()) as db:
        w = Workflow(db)
        t = w.create(p, "private-goal", "scope")["id"]
        other = w.create(p, "other", "scope")["id"]
        grant = w.request(t, "implementation", "dev")["id"]
        w.resolve(grant, approve=True, reason="ok")
    held = assignments.assign(t, pool.Role.CODER, "dev", MockAdapter())
    with registry(database_path()) as db:
        Workflow(db).record(grant)
    cp = checkpoints.save(p, t, "private-note", "next")["id"]
    return SimpleNamespace(key=(p, t, cp), held=held["id"], other=other)


def inspect(case, reader):
    before = database_path().read_bytes()
    report = quota.plan(*case.key, reader)
    assert before == database_path().read_bytes()
    assert report["read_only"] and not report["transfer_authorized"]
    assert not report["execution_authorized"]
    assert "private-" not in str(report)
    return report


def test_explicit_alternative_only(case):
    pool.register("same", pool.Provider.CLAUDE, [pool.Role.CODER], "extra")
    pool.register("empty", pool.Provider.AGY, [pool.Role.CODER], "mock-c")
    a, b, c = QuotaScenario().list_agents()
    same = replace(b, provider="claude", alias="extra", pane_id="p4", terminal_id="t4")
    report = inspect(case, MockAdapter((replace(a, session_id="private-session"), b, c, same)))
    assert report["decision"] == "manual_review_only"
    assert report["approval_status"] == "consumed"
    assert "revise_task_and_obtain_new_target_approval" in report["required_before_transfer"]
    assert [r["id"] for r in report["candidates"]] == ["spare"]
    assert [r["id"] for r in report["excluded"]] == ["empty", "same"]
    assert all("provider_exhausted" in r["reasons"] for r in report["excluded"])
    with pytest.raises(ValueError):
        assignments.assign(case.key[1], pool.Role.CODER, "spare", QuotaScenario())


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"quota": Quota.UNKNOWN, "state": Availability.BLOCKED}, "quota_unconfirmed"),
        ({"quota": Quota.AVAILABLE}, "quota_available"),
        ({"state": Availability.WORKING}, "writer_active_or_uncertain"),
        ({"state": Availability.UNKNOWN}, "writer_active_or_uncertain"),
        ({"provider": "codex"}, "ambiguous_coder"),
        ({"alias": "missing"}, "unobserved_coder"),
        ({"pane_id": "w1:p2"}, "shared_execution_identity"),
    ],
)
def test_source(case, changes, reason):
    a, b, c = QuotaScenario().list_agents()
    report = inspect(case, MockAdapter((replace(a, **changes), b, c)))
    assert reason in report["blockers"] and not report["candidates"]


@pytest.mark.parametrize(
    "changes",
    [
        {"quota": Quota.UNKNOWN},
        {"quota": Quota.EXHAUSTED},
        {"state": Availability.WORKING},
        {"interactive_ready": None},
        {"provider": "agy"},
        {"alias": None},
    ],
)
def test_unavailable_alternatives(case, changes):
    a, b, c = QuotaScenario().list_agents()
    report = inspect(case, MockAdapter((a, replace(b, **changes), c)))
    assert report["quota"] == "exhausted"
    assert report["blockers"] == ["no_confirmed_alternative"]


def test_conflicting_provider_and_duplicate_alias(case):
    a, b, c = QuotaScenario().list_agents()
    for extra in (b, replace(c, provider="codex")):
        assert not inspect(case, MockAdapter((a, b, c, extra)))["candidates"]
    assert "ambiguous_coder" in inspect(case, MockAdapter((a, a, b)))["blockers"]


@pytest.mark.parametrize("case", [{"roles": {"coder": "dev"}}], indirect=True)
def test_project_policy(case):
    report = inspect(case, QuotaScenario())
    assert "role_not_permitted" in report["excluded"][0]["reasons"]


def test_conflict_and_stale_checkpoint(case):
    assignments.assign(case.other, pool.Role.PM, "spare", QuotaScenario())
    report = inspect(case, QuotaScenario())
    assert "already_assigned" in report["excluded"][0]["reasons"]
    p, t, cp = case.key
    checkpoints.save(p, t, "new", "next")
    assert "superseded_checkpoint" in inspect(case, QuotaScenario())["blockers"]

    def forbidden():
        pytest.fail("observation before scope check")

    for key in ((p, case.other, cp), ("other", t, cp), (p, t, "missing")):
        with pytest.raises(ValueError):
            quota.plan(*key, SimpleNamespace(list_agents=forbidden))


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("UPDATE approvals SET fingerprint='bad'", "stale_approval"),
        ("UPDATE approvals SET status='invalidated'", "invalid_implementation_approval"),
        ("UPDATE checkpoints SET revision=8", "stale_checkpoint"),
        ("UPDATE role_assignments SET revision=8", "assignment_mismatch"),
    ],
)
def test_invalid_evidence(case, sql, reason):
    with registry(database_path()) as db:
        db.execute(sql)
    report = inspect(case, QuotaScenario())
    assert reason in report["blockers"] and not report["candidates"]


def test_released_while_observing(case):
    def change():
        assignments.release(case.held)
        return QuotaScenario().list_agents()

    result = quota.plan(*case.key, SimpleNamespace(list_agents=change))
    assert "assignment_changed_during_observation" in result["blockers"]
    assert "missing_assignment" in result["blockers"] and not result["candidates"]


def test_stale_and_invalid_observations(case, monkeypatch):
    assert inspect(case, MockAdapter((None,)))["observation"] == "invalid_observation"
    monkeypatch.setattr(quota, "monotonic", iter([1, 10]).__next__)
    result = inspect(case, QuotaScenario())
    assert result["observation"] == "stale_observation"
    assert result["quota"] == "unknown" and not result["candidates"]
