from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol


class Availability(StrEnum):
    IDLE = "idle"
    WORKING = "working"
    BLOCKED = "blocked"
    DONE = "done"
    UNKNOWN = "unknown"


class Quota(StrEnum):
    UNKNOWN = "unknown"
    AVAILABLE = "available"
    EXHAUSTED = "exhausted"


@dataclass(frozen=True)
class AgentSnapshot:
    name: str
    state: Availability
    quota: Quota = Quota.UNKNOWN
    workspace_id: str | None = None
    pane_id: str | None = None
    terminal_id: str | None = None
    session_id: str | None = field(default=None, repr=False)
    provider: str | None = None
    alias: str | None = field(default=None, repr=False)
    interactive_ready: bool | None = None


class AgentReader(Protocol):
    def list_agents(self) -> tuple[AgentSnapshot, ...]: ...


@dataclass(frozen=True)
class WorkspaceSnapshot:
    workspace_id: str
    state: Availability


@dataclass(frozen=True)
class PaneSnapshot:
    workspace_id: str
    pane_id: str
    terminal_id: str
    state: Availability
    session_id: str | None = field(default=None, repr=False)


class InventoryReader(AgentReader, Protocol):
    def list_workspaces(self) -> tuple[WorkspaceSnapshot, ...]: ...

    def list_panes(self) -> tuple[PaneSnapshot, ...]: ...
