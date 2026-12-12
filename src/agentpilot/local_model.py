"""In-process capability probe only. No endpoint, loader or inference path."""

from enum import StrEnum
from typing import Protocol

from agentpilot.profiles import current


class Capability(StrEnum):
    SIMULATED = "simulated"
    UNAVAILABLE = "unavailable"


class LocalModelAdapter(Protocol):
    def probe(self) -> Capability: ...


class MockLocalModel:
    def probe(self) -> Capability:
        return Capability.SIMULATED


def inspect_model(*, mock: bool = False) -> dict:
    adapter: LocalModelAdapter | None = MockLocalModel() if mock else None
    return {
        "profile": current(),
        "adapter": "mock" if adapter else "none",
        "capability": adapter.probe() if adapter else Capability.UNAVAILABLE,
        "model_loaded": False,
        "inference_enabled": False,
        "external_transmission": False,
        "paid_fallback": False,
    }
