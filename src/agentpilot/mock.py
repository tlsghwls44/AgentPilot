from dataclasses import dataclass

from agentpilot.agents import AgentSnapshot, Availability, Quota


@dataclass(frozen=True)
class MockAdapter:
    agents: tuple[AgentSnapshot, ...] = (
        AgentSnapshot("mock-a", Availability.IDLE),
        AgentSnapshot("mock-b", Availability.WORKING, Quota.AVAILABLE),
        AgentSnapshot("mock-c", Availability.IDLE, Quota.EXHAUSTED),
    )

    def list_agents(self) -> tuple[AgentSnapshot, ...]:
        return self.agents
