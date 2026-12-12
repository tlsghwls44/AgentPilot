import json
import socket
import subprocess

import pytest
from typer.testing import CliRunner

from agentpilot import assignments, checkpoints, pool, projects
from agentpilot.cli import app
from agentpilot.mock import MockAdapter
from agentpilot.storage import database_path, registry
from agentpilot.workflow import Workflow


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("No network or external command expected")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(subprocess, "Popen", blocked)


def new_task(folder):
    folder.mkdir()
    pid = projects.register(folder, None, 50, {})["id"]
    with registry(database_path()) as db:
        w = Workflow(db)
        w.decision(pid, "unrelated project decision", "not task-scoped")
        return pid, w.create(pid, "예시 목표", "작업 범위")["id"]


@pytest.fixture
def key(tmp_path):
    return new_task(tmp_path / "first")


def cli(*args, fail=False):
    result = CliRunner().invoke(app, ["handoff", *args])
    assert result.exit_code == (2 if fail else 0), (result.exception, result.output)
    return json.loads(result.stderr if fail else result.stdout)


def save(key):
    return checkpoints.save(*key, "구현 요약", "남은 일")["id"]


def request(key, *, grant=False):
    with registry(database_path()) as db:
        w = Workflow(db)
        rid = w.request(key[1], "implementation", "dev")["id"]
        if grant:
            w.resolve(rid, approve=True, reason="private rationale")
        return rid


@pytest.mark.parametrize(
    "role,focus", [("pm", "decision"), ("coder", "changes"), ("reviewer", "review_request")]
)
def test_role_notes_are_data_not_claims(key, role, focus):
    cp = save(key)
    value = '$(echo example) && task approve "data"'
    item = cli(
        "create",
        *key,
        cp,
        role,
        "--changes",
        "수정 사항",
        "--decision",
        "선택 근거",
        "--review-request",
        value,
        "--limitations",
        "실환경 미확인",
        "--prohibited",
        "외부 전송 금지",
    )
    raw = database_path().read_bytes()
    view = cli("show", *key, item["id"])
    assert view["role"] == role and view["read_only"]
    assert focus in view["user_notes"]["role_focus"]
    notes = view["user_notes"]["role_focus"] | view["user_notes"]["additional"]
    assert notes["verification"] is None and notes["limitations"] == "실환경 미확인"
    assert notes["review_request"] == value and notes["prohibited"] == "외부 전송 금지"
    assert notes["completed"] == "구현 요약" and notes["remaining"] == "남은 일"
    assert view["checkpoint"]["goal"] == "예시 목표"
    assert view["checkpoint"]["historical_implementation_approval"] is None
    assert view["current"]["implementation_approval_record"] is None
    assert view["current"]["pending_request"] is None
    assert not view["approval_changed"]
    assert "unrelated project decision" not in json.dumps(view)
    assert cli("list", *key)[0]["id"] == item["id"]
    assert database_path().read_bytes() == raw


def test_pending_cannot_be_retroactively_approved(key):
    rid = request(key)
    cp = save(key)
    item = cli("create", *key, cp, "pm")
    view = cli("show", *key, item["id"])
    assert view["current"]["pending_request"]["id"] == rid
    with registry(database_path()) as db:
        Workflow(db).resolve(rid, approve=True, reason="private rationale")
    view = cli("show", *key, item["id"])
    assert view["approval_changed"] and view["warning"]
    assert view["checkpoint"]["historical_implementation_approval"] is None
    assert view["current"]["implementation_approval_record"]["scope"] == "작업 범위"
    assert view["current"]["pending_request"] is None
    assert cli("create", *key, cp, "coder")["approval_changed"]
    for token in ("private rationale", "fingerprint", "snapshot", "path", "policy"):
        assert token not in json.dumps(view)


def test_revoked_grant_remains_historical(key):
    rid = request(key, grant=True)
    cp = save(key)
    with registry(database_path()) as db:
        Workflow(db).revise(key[1], "변경 범위")
    item = cli("create", *key, cp, "coder")
    assert item["approval_changed"] and item["revision_changed"]
    raw = database_path().read_bytes()
    view = cli("show", *key, item["id"])
    assert view["saved_approval_status_now"] == "invalidated"
    assert view["checkpoint"]["historical_implementation_approval"]["request_id"] == rid
    assert view["current"]["approval"]["status"] == "none"
    assert view["current"]["implementation_approval_record"] is None
    assert view["current"]["scope"] == "변경 범위"
    assert view["warning"] and database_path().read_bytes() == raw
    with registry(database_path()) as db, pytest.raises(ValueError):
        Workflow(db).record(rid)


def test_approval_identity_and_active_reservation(key):
    pool.register("dev", pool.Provider.CLAUDE, [pool.Role.CODER], "mock-a")
    rid = request(key, grant=True)
    held = assignments.assign(key[1], pool.Role.CODER, "dev", MockAdapter())
    with registry(database_path()) as db:
        Workflow(db).record(rid)
    cp = save(key)
    before = assignments.listing()
    item = cli("create", *key, cp, "reviewer", "--verification", "일부만 확인")
    raw = database_path().read_bytes()
    view = cli("show", *key, item["id"])
    assert view["current"]["state"] == "implementing"
    assert view["current"]["approval"]["status"] == "consumed"
    assert view["user_notes"]["role_focus"]["verification"] == "일부만 확인"
    assert database_path().read_bytes() == raw
    assert assignments.listing() == before and before[0]["id"] == held["id"]


def test_git_gate_is_distinct_from_implementation(key):
    projects.project(key[0], settings={"git_policy": "write"})
    rid = request(key, grant=True)
    with registry(database_path()) as db:
        w = Workflow(db)
        w.record(rid)
        w.submit(key[1], "change")
        w.review(key[1], "other", "change", passed=True, reason="ok")
        gate = w.request(key[1], "commit", "change")
    item = cli("create", *key, save(key), "pm")
    view = cli("show", *key, item["id"])
    assert view["current"]["pending_request"]["id"] == gate["id"]
    assert view["checkpoint"]["historical_implementation_approval"]["request_id"] == rid


def test_no_unverified_scope(key):
    rid = request(key, grant=True)
    cp = save(key)
    with registry(database_path()) as db:
        db.execute("UPDATE approvals SET fingerprint='invalid' WHERE id=?", (rid,))
    item = cli("create", *key, cp, "coder")
    view = cli("show", *key, item["id"])
    assert view["checkpoint"]["historical_implementation_approval"] is None
    assert view["current"]["implementation_approval_record"] is None


def test_task_project_isolation(key, tmp_path):
    other = new_task(tmp_path / "second")
    with registry(database_path()) as db:
        sibling = (key[0], Workflow(db).create(key[0], "sibling", "other")["id"])
    cp = save(key)
    item = cli("create", *key, cp, "coder")
    raw = database_path().read_bytes()
    for wrong in (other, sibling, (other[0], key[1]), (key[0], other[1])):
        cli("create", *wrong, cp, "pm", fail=True)
        cli("show", *wrong, item["id"], fail=True)
    assert not cli("list", *other) and not cli("list", *sibling)
    cli("list", other[0], key[1], fail=True)
    assert database_path().read_bytes() == raw


def test_schema_five_preservation_and_read_only(key):
    cp = save(key)
    with registry(database_path()) as db:
        db.execute("DROP TABLE git_baselines")
        db.execute("DROP TABLE handoffs")
        db.execute("PRAGMA user_version=5")
    raw = database_path().read_bytes()
    cli("list", *key, fail=True)
    cli("show", *key, "missing", fail=True)
    assert database_path().read_bytes() == raw
    item = cli("create", *key, cp, "pm")
    assert checkpoints.show(*key, cp)["notes"]["completed"] == "구현 요약"
    assert cli("show", *key, item["id"])["checkpoint"]["id"] == cp


def test_no_creation_from_reads():
    db = database_path()
    cli("list", "p", "t", fail=True)
    cli("show", "p", "t", "h", fail=True)
    assert not db.parent.exists()


def test_no_invalid_or_inactive_writes(key):
    cp = save(key)
    for note in (" ", "a" * 1001, "a\nb"):
        cli("create", *key, cp, "pm", "--decision", note, fail=True)
    assert not cli("list", *key)
    item = cli("create", *key, cp, "pm")
    projects.project(key[0], active=False)
    cli("create", *key, cp, "pm", fail=True)
    assert not cli("show", *key, item["id"])["current"]["active"]
