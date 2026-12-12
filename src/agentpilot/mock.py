from dataclasses import dataclass, replace

from agentpilot.agents import (
    AgentSnapshot,
    Availability,
    PaneSnapshot,
    Quota,
    WorkspaceSnapshot,
)


class QuotaScenario:
    """Synthetic follow-up to the normal mock-a reservation."""

    def __init__(self, *, failed=False):
        self.failed = failed

    def list_agents(self) -> tuple[AgentSnapshot, ...]:
        if self.failed:
            raise TimeoutError
        a, b, c = MockAdapter().list_agents()
        return (
            replace(a, quota=Quota.EXHAUSTED),
            replace(b, state=Availability.IDLE),
            c,
        )


@dataclass(frozen=True)
class MockAdapter:
    agents: tuple[AgentSnapshot, ...] = (
        AgentSnapshot(
            "mock-a",
            Availability.IDLE,
            Quota.UNKNOWN,
            "w1",
            "w1:p1",
            "t1",
            "demo",
            provider="claude",
            alias="mock-a",
            interactive_ready=True,
        ),
        AgentSnapshot(
            "mock-b",
            Availability.WORKING,
            Quota.AVAILABLE,
            "w1",
            "w1:p2",
            "t2",
            provider="codex",
            alias="mock-b",
            interactive_ready=True,
        ),
        AgentSnapshot(
            "mock-c",
            Availability.IDLE,
            Quota.EXHAUSTED,
            "w1",
            "w1:p3",
            "t3",
            provider="agy",
            alias="mock-c",
            interactive_ready=True,
        ),
    )

    def list_agents(self) -> tuple[AgentSnapshot, ...]:
        return self.agents

    def list_workspaces(self) -> tuple[WorkspaceSnapshot, ...]:
        return (WorkspaceSnapshot("w1", Availability.WORKING),)

    def list_panes(self) -> tuple[PaneSnapshot, ...]:
        return tuple(
            PaneSnapshot(
                a.workspace_id or "w1",
                a.pane_id or f"w1:p{i}",
                a.terminal_id or f"t{i}",
                a.state,
                a.session_id,
            )
            for i, a in enumerate(self.agents, 1)
        )
