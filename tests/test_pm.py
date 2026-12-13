import json
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agentpilot import assignments, checkpoints, handoffs, pm, pool, projects
from agentpilot.cli import app
from agentpilot.mock import MockAdapter
from agentpilot.storage import database_path, registry
from agentpilot.workflow import Workflow


@pytest.mark.parametrize(
    "age,end,event,status",
    [
        (0, 200, None, "unconfirmed"),
        (61, 200, "exhausted", "stale"),
        (0, 100, "exhausted", "reset"),
        (0, 200, "login_expired", "login_expired"),
        (0, 200, "blocked", "blocked"),
        (0, 200, "failure", "failure"),
        (0, 200, "exhausted", "explicit_exhaustion"),
        (0, None, "exhausted", "missing"),
        (-1, 200, None, "stale"),
    ],
)
def test_window(age, end, event, status):
    packet = {
        "rate_limits": {
            k: {"used_percentage": 100, "resets_at": end} for k in ["five_hour", "seven_day"]
        }
    }
    assert pm.usage(packet, 100 - age, 100, event)["status"] == status
    assert pm.usage({}, 100, 100, "exhausted")["status"] == "missing"


def test_filter():
    result = CliRunner().invoke(
        app,
        ["pool", "claude-usage", "100"],
        input='{"secret":"hidden","rate_limits":{"five_hour":{"used_percentage":true,"resets_at":5}}}',
    )
    assert result.exit_code == 0, result.output
    assert "hidden" not in result.stdout and json.loads(result.stdout)["windows"] == {}


def test_preview(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "app"))
    root = tmp_path / "proj"
    root.mkdir()
    p = projects.register(root, None, 50, {})["id"]
    pool.register("lead", pool.Provider.CLAUDE, [pool.Role.PM], "mock-a")
    pool.register("dual", pool.Provider.CODEX, [pool.Role.PM, pool.Role.CODER], "mock-b")
    with registry(database_path()) as db:
        t = Workflow(db).create(p, "goal", "scope")["id"]
    assignments.assign(t, pool.Role.PM, "lead", MockAdapter())
    cp = checkpoints.save(p, t, "done", "next")["id"]
    h = handoffs.create(p, t, cp, pool.Role.PM, prohibited="no changes")["id"]
    key = p, t, h
    assert pm.preview(*key, "offline")["decision"] == "blocked"
    assert pm.preview(*key, "mock")["reason"] == "no_distinct_available_pair"
    pool.register("dev", pool.Provider.AGY, [pool.Role.CODER], "mock-c")
    before = database_path().read_bytes()
    r = CliRunner().invoke(app, ["pool", "pm-plan", *key, "--source", "mock"])
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)
    assert (
        data["simulated"]
        and data["pm_candidate"] == "dual"
        and data["coder_candidate"] == "dev"
    )
    assert data["next_step"] == "next" and data["checkpoint_id"] == cp
    assert data["pm_notes"] == {"prohibited": "no changes"}
    if os.environ.get("AGENTPILOT_TEST_EXE") == "1":
        exe = Path(__file__).resolve().parents[1] / "dist" / "AgentPilot.exe"
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "LOCALAPPDATA")}
        env.update(PATH="", TEMP=str(tmp_path), TMP=str(tmp_path))

        def frozen(*args):
            return json.loads(
                subprocess.check_output(
                    [str(exe), *args],
                    env=env,
                    cwd=tmp_path,
                    stdin=subprocess.DEVNULL,
                    timeout=60,
                )
            )

        result = frozen("pool", "pm-plan", *key, "--source", "mock")
        assert result["pm_candidate"] == "dual" and result["next_step"] == "next"
        assert result["simulated"] and not result["transfer_authorized"]
        roles = frozen("dashboard", "--roles", "--json")["projects"][0]["tasks"][0]
        assert roles["reservations"][0]["agent"] == "lead"
        assert roles["reservations"][0]["availability"] == "unknown"
    assert not data["approval_inherited"] and not data["execution_authorized"]
    assert before == database_path().read_bytes()
    with registry(database_path()) as db:
        Workflow(db).decision(p, "rule", "reason")
    assignment = assignments.listing(t)[0]
    assignments.release(assignment["id"])
    assert pm.preview(*key, "mock")["reason"] == "pm_unconfirmed"
    from agentpilot.dashboard import snapshot

    assert snapshot(p, "pm")["projects"][0]["decisions"][0]["summary"] == "rule"
    assignments.assign(t, pool.Role.PM, "lead", MockAdapter())
    checkpoints.save(p, t, "new", "stop")
    assert pm.preview(*key, "mock")["decision"] == "blocked"
    with registry(database_path()) as db:
        Workflow(db).request(t, "implementation", "dev")
    assert pm.preview(*key, "mock")["decision"] == "blocked"
