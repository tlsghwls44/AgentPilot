"""Resolve local storage without creating any files."""

import os
from pathlib import Path


def data_root() -> Path:
    value = os.environ.get("LOCALAPPDATA", "")
    path = Path(value)
    if not path.is_absolute() or path.drive.startswith("\\\\"):
        raise ValueError("LOCALAPPDATA must be an absolute local path")
    return path / "AgentPilot"
