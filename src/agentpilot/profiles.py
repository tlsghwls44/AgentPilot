"""Per-invocation selection. Never infer a profile from a project, path or previous run."""

import os
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum


class Profile(StrEnum):
    PERSONAL = "personal"
    COMPANY = "company"


_current: ContextVar[Profile | None] = ContextVar("profile", default=None)


def current() -> Profile:
    return _current.get() or Profile(os.environ.get("AGENTPILOT_PROFILE", "personal"))


@contextmanager
def select(value: str | None):
    configured = os.environ.get("AGENTPILOT_PROFILE")
    chosen = Profile(value) if value is not None else current()
    if configured is not None and Profile(configured) != chosen:
        raise ValueError("Conflicting profile")
    if _current.get() is not None and _current.get() != chosen:
        raise ValueError("Mixed profiles")
    token = _current.set(chosen)
    try:
        yield chosen
    finally:
        _current.reset(token)


def restricted() -> bool:
    return current() is Profile.COMPANY
