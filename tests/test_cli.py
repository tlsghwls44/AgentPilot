import json
import socket
import subprocess
from importlib.metadata import version

import pytest
from typer.testing import CliRunner

from agentpilot import __version__
from agentpilot.agents import AgentReader, Availability, Quota
from agentpilot.cli import app
from agentpilot.mock import MockAdapter

runner = CliRunner()


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected network or subprocess access")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "한글 경로"))
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    yield
    assert not list(tmp_path.iterdir())


def test_version():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert __version__ == version("agentpilot")
    assert result.stdout.strip() == f"AgentPilot {__version__}"


@pytest.mark.parametrize("command", ["--help", "status", "demo"])
def test_offline(command):
    result = runner.invoke(app, [command])
    assert result.exit_code == 0
    assert result.stdout
    if command == "demo":
        assert "synthetic" in result.stdout and "exhausted" in result.stdout


def test_local_defaults(tmp_path):
    result = runner.invoke(app, ["status", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "profile": "personal",
        "company_restrictions": False,
        "paid_fallback": False,
        "data_root": str(tmp_path / "한글 경로" / "AgentPilot"),
        "external_transmission": False,
        "telemetry": False,
        "live_agents_enabled": False,
    }


@pytest.mark.parametrize("path", [None, "", "relative", r"\\server\share"])
def test_invalid_storage(monkeypatch, path):
    if path is None:
        monkeypatch.delenv("LOCALAPPDATA")
    else:
        monkeypatch.setenv("LOCALAPPDATA", path)
    result = runner.invoke(app, ["status", "--json"])
    assert result.exit_code == 2
    assert "LOCALAPPDATA" in result.stderr


def test_pool():
    reader: AgentReader = MockAdapter()
    first, _, last = reader.list_agents()
    assert first.quota == Quota.UNKNOWN
    assert last.state == Availability.IDLE
    assert last.quota == Quota.EXHAUSTED
    assert MockAdapter(()).list_agents() == ()
