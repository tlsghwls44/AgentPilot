"""Project metadata only. Never run commands from a project or its policy."""

import json
import os
import sqlite3
import tomllib
from pathlib import Path
from uuid import uuid4

from agentpilot.paths import app_root
from agentpilot.profiles import restricted
from agentpilot.storage import database_path, has_git_marker, local_path, registry
from agentpilot.workflow import Workflow


def read_settings(file: Path) -> dict:
    path = local_path(file)
    if path.is_relative_to(local_path(app_root())) or path.stat().st_nlink > 1:
        raise ValueError("Unsafe project settings path")
    with path.open("rb") as source:
        settings = tomllib.load(source)
    allowed = {"roles", "workflow", "approval_gates", "build", "test", "git_policy"}
    if settings.keys() - allowed:
        raise ValueError("Unknown project setting")
    for key, value in settings.items():
        if key == "roles":
            if not isinstance(value, dict):
                raise ValueError("roles must be a table")
            values = list(value.values())
        elif key in ("workflow", "git_policy"):
            values = [value]
        else:
            if not isinstance(value, list):
                raise ValueError(f"{key} must be a string array")
            values = value
        if any(not isinstance(item, str) or not item.strip() for item in values):
            raise ValueError(f"Invalid value for {key}")
    return settings


def public(row: sqlite3.Row) -> dict:
    item = dict(row)
    del item["path_key"]
    item["active"] = bool(item["active"])
    item["git_marker"] = bool(item["git_marker"])
    item["settings"] = json.loads(item["settings"])
    return item


def validate_name(name: str) -> str:
    if not name.strip() or not name.isprintable():
        raise ValueError("Use a non-empty printable name")
    return name.strip()


def _profile_policy(settings: dict) -> None:
    if restricted() and (
        settings.get("workflow", "local") != "local"
        or settings.get("git_policy", "read-only") != "read-only"
    ):
        raise ValueError("Company projects require local workflow and read-only Git policy")


def register(path: Path, name: str | None, priority: int, settings: dict) -> dict:
    _profile_policy(settings)
    root = local_path(path)
    if not root.is_dir():
        raise ValueError("Project must be an existing directory")
    db = database_path()
    storage = local_path(app_root())
    if root.is_relative_to(storage) or storage.is_relative_to(root):
        raise ValueError("Project and AgentPilot storage must not overlap")
    if ".git" in (part.lower() for part in root.parts):
        raise ValueError("Git metadata cannot be registered")
    marker = has_git_marker(root)
    if not marker and any(has_git_marker(p) for p in root.parents):
        raise ValueError("Register the Git checkout root")
    label = validate_name(root.name if name is None else name)
    key = os.path.normcase(str(root))
    with registry(db) as conn:
        if conn.execute("SELECT 1 FROM projects WHERE path_key=?", (key,)).fetchone():
            raise ValueError("Project already registered, including inactive projects")
        row = conn.execute(
            """INSERT INTO projects (id,path,path_key,name,priority,git_marker,settings)
               VALUES (?,?,?,?,?,?,?) RETURNING *""",
            (str(uuid4()), str(root), key, label, priority, marker, json.dumps(settings)),
        ).fetchone()
        return public(row)


def list_projects(include_inactive: bool) -> list[dict]:
    with registry(database_path()) as conn:
        rows = conn.execute(
            "SELECT * FROM projects WHERE active=1 OR ? ORDER BY priority DESC,name,id",
            (include_inactive,),
        )
        return [public(row) for row in rows]


def project(project_id: str, *, name=None, priority=None, active=None, settings=None) -> dict:
    if settings is not None:
        _profile_policy(settings)
    with registry(database_path()) as conn:
        row = conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown project ID")
        if all(value is None for value in (name, priority, active, settings)):
            return public(row)
        updated = conn.execute(
            """UPDATE projects SET name=?,priority=?,active=?,settings=?
               WHERE id=? RETURNING *""",
            (
                row["name"] if name is None else validate_name(name),
                row["priority"] if priority is None else priority,
                row["active"] if active is None else active,
                row["settings"] if settings is None else json.dumps(settings),
                project_id,
            ),
        ).fetchone()
        if row["active"] != updated["active"] or json.loads(row["settings"]) != json.loads(
            updated["settings"]
        ):
            Workflow(conn).policy_changed(project_id)
        return public(updated)
