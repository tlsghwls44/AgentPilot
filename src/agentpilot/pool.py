"""Global registration and one-shot availability. No session storage."""

import json
import re
from enum import StrEnum

from agentpilot.agents import AgentSnapshot, Availability, Quota
from agentpilot.storage import database_path, registry


class Provider(StrEnum):
    CLAUDE = "claude"
    CODEX = "codex"
    AGY = "agy"


class Role(StrEnum):
    PM = "pm"
    CODER = "coder"
    REVIEWER = "reviewer"


def providers() -> list[dict]:
    with registry(database_path()) as db:
        counts = dict(db.execute("SELECT provider, count(*) FROM agents GROUP BY provider"))
        registered = {row[0] for row in db.execute("SELECT id FROM providers")}
    return [
        {"provider": p, "registered": p in registered, "agents": counts.get(p, 0)}
        for p in Provider
    ]


def register_provider(provider: Provider):
    with registry(database_path()) as db:
        db.execute("INSERT OR IGNORE INTO providers(id) VALUES(?)", (provider,))
    return {"provider": provider, "registered": True}


def register(agent_id: str, provider: Provider, roles: list[Role], alias: str | None):
    for value in (agent_id, alias):
        if value is not None and not re.fullmatch("[a-z][a-z0-9_-]{0,31}", value):
            raise ValueError("Use a short lowercase agent ID or alias")
    if not roles:
        raise ValueError("At least one role is required")
    roles = sorted(set(Role(role) for role in roles))
    with registry(database_path()) as db:
        if db.execute(
            "SELECT 1 FROM agents WHERE id=? OR alias=?", (agent_id, alias)
        ).fetchone():
            raise ValueError("Agent ID or Herdr alias already registered")
        db.execute("INSERT OR IGNORE INTO providers(id) VALUES(?)", (provider,))
        db.execute(
            "INSERT INTO agents(id, provider, roles, alias) VALUES(?,?,?,?)",
            (agent_id, provider, json.dumps(roles), alias),
        )
    return {"id": agent_id, "provider": provider, "roles": roles, "linked": alias is not None}


def registrations(role: Role | None = None, project: str | None = None) -> list[dict]:
    with registry(database_path()) as db:
        allowed = {}
        if project is not None:
            row = db.execute(
                "SELECT settings FROM projects WHERE id=? AND active=1", (project,)
            ).fetchone()
            if not row:
                raise ValueError("Unknown or inactive project")
            allowed = json.loads(row["settings"]).get("roles", {})
        result = []
        for row in db.execute("""SELECT a.*, r.id AS assignment_id FROM agents a
                                LEFT JOIN role_assignments r
                                ON r.agent_id=a.id AND r.released_at IS NULL ORDER BY a.id"""):
            roles = json.loads(row["roles"])
            if role is not None:
                if role not in roles or (allowed and allowed.get(role) != row["id"]):
                    continue
            result.append({**row, "roles": roles})
        return result


def observe(agent: dict, snapshots: tuple[AgentSnapshot, ...] | None, *, failed=False) -> dict:
    alias = agent["alias"]
    view = {
        "id": agent["id"],
        "provider": agent["provider"],
        "roles": agent["roles"],
        "state": None,
        "has_session_id": None,
        "quota": Quota.UNKNOWN,
        "available": False,
    }
    if agent.get("assignment_id"):
        return dict(view, availability="assigned")
    if not alias:
        return dict(view, availability="unlinked")
    if failed:
        return dict(view, availability="disconnected")
    if snapshots is None:
        return dict(view, availability="not_checked")
    matches = [s for s in snapshots if s.alias == alias]
    if not matches:
        return dict(view, availability="unobserved")
    if len(matches) != 1 or matches[0].provider != agent["provider"]:
        return dict(view, availability="ambiguous")
    item = matches[0]
    view.update(state=item.state, has_session_id=item.session_id is not None, quota=item.quota)
    if item.state != Availability.IDLE:
        return dict(view, availability=item.state)
    if item.quota == Quota.EXHAUSTED:
        return dict(view, availability="exhausted")
    if item.interactive_ready is not True:
        return dict(
            view,
            availability="readiness_unknown" if item.interactive_ready is None else "not_ready",
        )
    return dict(view, availability="available", available=True)
