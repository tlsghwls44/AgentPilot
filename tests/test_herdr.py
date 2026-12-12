import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agentpilot import herdr
from agentpilot.agents import Availability, InventoryReader, Quota
from agentpilot.cli import app
from agentpilot.herdr import HerdrAdapter, HerdrError
from agentpilot.mock import MockAdapter

SESSION = {"source": "synthetic", "agent": "mock", "kind": "id", "value": "private-id"}
PANE = {
    "workspace_id": "w1",
    "pane_id": "w1:p2",
    "terminal_id": "t1",
    "tab_id": "w1:t1",
    "focused": True,
    "revision": 1,
    "agent_status": "blocked",
    "agent_session": SESSION,
}


def response(kind, rows):
    return json.dumps(
        {"id": "test", "result": {"type": f"{kind}_list", f"{kind}s": rows}}
    ).encode()


@pytest.fixture
def fake(monkeypatch):
    outputs = {
        ("--version",): b"herdr 0.9.5\n",
        ("api", "schema", "--json"): b'{"protocol":22,"schema_version":1}',
        ("workspace", "list"): response(
            "workspace",
            [
                {
                    "workspace_id": "w1",
                    "number": 1,
                    "label": "private-label",
                    "focused": True,
                    "pane_count": 1,
                    "tab_count": 1,
                    "active_tab_id": "w1:t1",
                    "agent_status": "working",
                }
            ],
        ),
        ("pane", "list"): response("pane", [{**PANE, "cwd": "private-directory"}]),
        ("agent", "list"): response("agent", [{**PANE, "name": "private-name"}]),
    }
    calls = []

    def run(args, **options):
        assert args[0] == "herdr.exe"
        assert not options["shell"] and options["stdin"] == subprocess.DEVNULL
        assert options["timeout"] == 5 and options["capture_output"]
        command = tuple(args[1:])
        calls.append(command)
        data = outputs[command]
        if isinstance(data, Exception):
            raise data
        if isinstance(data, subprocess.CompletedProcess):
            return data
        return subprocess.CompletedProcess(args, 0, data, b"")

    monkeypatch.setattr(herdr, "executable", lambda: Path("herdr.exe"))
    monkeypatch.setattr(subprocess, "run", run)
    return outputs, calls


def test_inventory_contract(fake):
    for reader in (MockAdapter(), HerdrAdapter()):
        check_reader(reader)
    agent = HerdrAdapter().list_agents()[0]
    assert agent.session_id == "private-id" and "private-id" not in repr(agent)
    assert agent.state == Availability.BLOCKED and agent.quota == Quota.UNKNOWN
    assert agent.terminal_id == "t1" and agent.name == "private-name"


def check_reader(reader: InventoryReader):
    workspace = reader.list_workspaces()[0]
    pane = reader.list_panes()[0]
    agent = reader.list_agents()[0]
    assert workspace.workspace_id == pane.workspace_id == agent.workspace_id
    assert pane.pane_id == agent.pane_id
    assert pane.session_id == agent.session_id


@pytest.mark.parametrize("kind", ["agents", "panes", "workspaces"])
def test_projection(fake, kind):
    result = CliRunner().invoke(app, ["herdr", kind])
    assert result.exit_code == 0 and "private" not in result.output
    assert json.loads(result.stdout)["source"] == "herdr"
    assert fake[1] == [("--version",), ("api", "schema", "--json"), (kind[:-1], "list")]


@pytest.mark.parametrize("kind", ["agents", "panes", "workspaces"])
def test_mock_offline(fake, kind):
    result = CliRunner().invoke(app, ["herdr", kind, "--mock"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["source"] == "mock"
    assert fake[1] == []


@pytest.mark.parametrize("status", ["idle", "done", "unknown", "working", "blocked", "future"])
def test_status_and_path_ref(fake, status):
    fake[0]["agent", "list"] = response(
        "agent",
        [
            {**PANE, "agent_status": status, "agent_session": dict(SESSION, kind="path")},
            {**PANE, "agent_session": None},
        ],
    )
    agent, other = HerdrAdapter().list_agents()
    assert agent.session_id is other.session_id is None
    assert agent.name == PANE["pane_id"]
    assert agent.state == ("unknown" if status == "future" else status)


def test_empty_inventory(fake):
    fake[0]["agent", "list"] = response("agent", [])
    assert HerdrAdapter().list_agents() == ()


@pytest.mark.parametrize(
    "bad,code",
    [
        (b"private-data", "invalid_json"),
        (b'{"error":{"message":"private"}}', "server_error"),
        (response("agent", [{}]), "invalid_response"),
        (response("pane", []), "invalid_response"),
        (response("agent", [{**PANE, "agent_session": {"id": "private"}}]), "invalid_response"),
        (PermissionError("private"), "access_denied"),
        (FileNotFoundError("private"), "not_found"),
        (OSError("private"), "launch_failed"),
        (subprocess.TimeoutExpired("private", 5, output=b"private"), "timeout"),
        (subprocess.CompletedProcess([], 1, b"", b"private os error 5"), "access_denied"),
        (subprocess.CompletedProcess([], 1, b"", b"private"), "command_failed"),
    ],
)
def test_fail_closed(fake, bad, code):
    fake[0]["agent", "list"] = bad
    result = CliRunner().invoke(app, ["herdr", "agents"])
    assert result.exit_code == 2
    assert not result.stdout and json.loads(result.stderr) == {"error": code}
    assert len(fake[1]) == 3


def test_incompatible_never_queries_server(fake):
    outputs, calls = fake
    outputs["api", "schema", "--json"] = b'{"protocol":23,"schema_version":1}'
    with pytest.raises(HerdrError, match="unsupported_schema"):
        HerdrAdapter().list_agents()
    outputs["--version",] = b"herdr 0.9.6"
    with pytest.raises(HerdrError, match="unsupported_version"):
        HerdrAdapter().list_panes()
    assert calls == [("--version",), ("api", "schema", "--json"), ("--version",)]


def test_ignore_checkout_executable(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "herdr.exe").touch()
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(HerdrError, match="not_found"):
        HerdrAdapter()
