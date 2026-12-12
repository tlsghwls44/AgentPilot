"""Resolve local storage without creating any files."""

import os
from pathlib import Path

from agentpilot.profiles import Profile, current


def app_root() -> Path:
    value = os.environ.get("LOCALAPPDATA", "")
    path = Path(value)
    if not path.is_absolute() or path.drive.startswith("\\\\") or ".." in path.parts:
        raise ValueError("LOCALAPPDATA must be an absolute local path")
    return path / "AgentPilot"


def data_root() -> Path:
    root = app_root()
    profile = current()
    return root / "profiles" / profile.value if profile is Profile.COMPANY else root
