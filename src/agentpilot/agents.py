from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class Availability(StrEnum):
    IDLE = "idle"
    WORKING = "working"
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


class AgentReader(Protocol):
    def list_agents(self) -> tuple[AgentSnapshot, ...]: ...
