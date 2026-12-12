"""Read-only Herdr 0.9.5 CLI adapter. Never persist or echo subprocess output."""

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from agentpilot.agents import AgentSnapshot, Availability, PaneSnapshot, WorkspaceSnapshot
from agentpilot.profiles import restricted

COMMANDS = {
    "version": ("--version",),
    "schema": ("api", "schema", "--json"),
    "workspace": ("workspace", "list"),
    "pane": ("pane", "list"),
    "agent": ("agent", "list"),
}


class HerdrError(Exception):
    """Only fixed error codes may reach the CLI."""


@dataclass(frozen=True)
class Compatibility:
    version: str
    protocol: int
    schema_version: int


SUPPORTED = Compatibility("0.9.5", 22, 1)


def executable() -> Path:
    # Do not let an executable in the current checkout shadow Herdr.
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        directory = Path(entry.strip('"'))
        if not directory.is_absolute() or directory.drive.startswith("\\\\"):
            continue
        candidate = directory / "herdr.exe"
        if candidate.is_file() and directory.resolve() != Path.cwd().resolve():
            return candidate
    raise HerdrError("not_found")


def document(data: bytes) -> dict:
    try:
        obj = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise HerdrError("invalid_json") from None
    if not isinstance(obj, dict):
        raise HerdrError("invalid_response")
    if "error" in obj:
        raise HerdrError("server_error")
    return obj


def string(row: dict, field: str) -> str:
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise HerdrError("invalid_response")
    return value


def state(row: dict) -> Availability:
    try:
        return Availability(string(row, "agent_status"))
    except ValueError:
        return Availability.UNKNOWN


def session_id(row: dict) -> str | None:
    ref = row.get("agent_session")
    if ref is None:
        return None
    if not isinstance(ref, dict):
        raise HerdrError("invalid_response")
    for key in ("source", "agent", "kind", "value"):
        string(ref, key)
    # A file reference is not a native ID. Never open or retain the path.
    return ref["value"] if ref["kind"] == "id" else None


def pane(row: dict) -> PaneSnapshot:
    return PaneSnapshot(
        string(row, "workspace_id"),
        string(row, "pane_id"),
        string(row, "terminal_id"),
        state(row),
        session_id(row),
    )


class HerdrAdapter:
    def __init__(self, timeout: float = 5):
        if restricted():
            raise HerdrError("profile_offline")
        if not 0 < timeout <= 60:
            raise HerdrError("invalid_timeout")
        self.timeout = timeout
        try:
            self.binary = executable()
        except OSError:
            raise HerdrError("launch_failed") from None

    def _read(self, operation: str) -> bytes:
        if restricted():
            raise HerdrError("profile_offline")
        try:
            result = subprocess.run(
                [str(self.binary), *COMMANDS[operation]],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=self.timeout,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise HerdrError("timeout") from None
        except FileNotFoundError:
            raise HerdrError("not_found") from None
        except PermissionError:
            raise HerdrError("access_denied") from None
        except OSError:
            raise HerdrError("launch_failed") from None
        if result.returncode:
            err = result.stderr.lower()
            if any(term in err for term in (b"denied", b"permission", b"os error 5")):
                raise HerdrError("access_denied")
            raise HerdrError("command_failed")
        return result.stdout

    def check(self) -> Compatibility:
        if self._read("version").strip() != f"herdr {SUPPORTED.version}".encode():
            raise HerdrError("unsupported_version")
        schema = document(self._read("schema"))
        protocol, version = schema.get("protocol"), schema.get("schema_version")
        if (
            type(protocol) is not int
            or type(version) is not int
            or Compatibility(SUPPORTED.version, protocol, version) != SUPPORTED
        ):
            raise HerdrError("unsupported_schema")
        return SUPPORTED

    def _rows(self, kind: str) -> list[dict]:
        self.check()
        response = document(self._read(kind))
        if not isinstance(response.get("id"), str):
            raise HerdrError("invalid_response")
        result = response.get("result")
        if not isinstance(result, dict) or result.get("type") != f"{kind}_list":
            raise HerdrError("invalid_response")
        rows = result.get(f"{kind}s")
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise HerdrError("invalid_response")
        return rows

    def list_workspaces(self) -> tuple[WorkspaceSnapshot, ...]:
        return tuple(
            WorkspaceSnapshot(string(row, "workspace_id"), state(row))
            for row in self._rows("workspace")
        )

    def list_panes(self) -> tuple[PaneSnapshot, ...]:
        return tuple(pane(row) for row in self._rows("pane"))

    def list_agents(self) -> tuple[AgentSnapshot, ...]:
        agents = []
        for row in self._rows("agent"):
            info = pane(row)
            name = row.get("name")
            if name is not None and not isinstance(name, str):
                raise HerdrError("invalid_response")
            label = row.get("agent")
            if label is not None and not isinstance(label, str):
                raise HerdrError("invalid_response")
            provider = {
                "claude": "claude",
                "codex": "codex",
                "agy": "agy",
                "antigravity-cli": "agy",
            }.get((label or "").casefold())
            ready = row.get("interactive_ready")
            for flag in ("interactive_ready", "launch_pending", "screen_detection_skipped"):
                if flag in row and not isinstance(row[flag], bool):
                    raise HerdrError("invalid_response")
            if row.get("launch_pending") or row.get("screen_detection_skipped"):
                ready = False
            agents.append(
                AgentSnapshot(
                    name=name or info.pane_id,
                    state=info.state,
                    workspace_id=info.workspace_id,
                    pane_id=info.pane_id,
                    terminal_id=info.terminal_id,
                    session_id=info.session_id,
                    provider=provider,
                    alias=name,
                    interactive_ready=ready,
                )
            )
        return tuple(agents)
