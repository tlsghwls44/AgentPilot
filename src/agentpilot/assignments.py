"""Manual reservations only. No execution, approval consumption, or automatic release."""

import sqlite3
from uuid import uuid4

from agentpilot.agents import AgentReader, AgentSnapshot, Quota
from agentpilot.pool import Role, observe
from agentpilot.storage import database_path, read_registry, registry
from agentpilot.workflow import Workflow, expect


def validate_stage(w: Workflow, task: dict, role: Role, agent_id: str):
    if role == Role.PM:
        expect(task["state"] == "draft", "PM assignment requires a draft")
    elif role == Role.REVIEWER:
        expect(task["state"] == "waiting_review", "Task is not waiting for review")
        w.independent(task["id"], agent_id)
    elif role == Role.CODER:
        if task["state"] == "implementing":
            expect(task["coder"] == agent_id, "Only the recorded coder can resume")
            return
        expect(task["state"] == "ready", "Implementation approval required")
        row = w.db.execute(
            """SELECT id FROM approvals WHERE task_id=? AND action='implementation'
               AND status='approved' AND revision=? AND target=?""",
            (task["id"], task["revision"], agent_id),
        ).fetchone()
        expect(row, "An implementation approval for this revision and coder is required")
        w.check(w.approval(row["id"]), "approved", "ready")
    else:
        raise ValueError("Unknown role")


def eligibility(
    w: Workflow,
    task: dict,
    role: Role,
    agent: dict,
    snapshots: tuple[AgentSnapshot, ...] | None,
    *,
    failed=False,
) -> dict:
    """Same checks for a preview and a reservation. Never mutate workflow state."""
    agent_id = agent["id"]
    reasons = []
    try:
        w.check_role(task, role, agent_id, assigning=True)
    except ValueError as exc:
        reasons.append(str(exc))
    try:
        validate_stage(w, task, role, agent_id)
    except ValueError as exc:
        reasons.append(str(exc))
    if w.db.execute(
        "SELECT 1 FROM role_assignments WHERE agent_id=? AND released_at IS NULL",
        (agent_id,),
    ).fetchone():
        reasons.append("Agent already assigned")
    if w.db.execute(
        "SELECT 1 FROM role_assignments WHERE task_id=? AND role=? AND released_at IS NULL",
        (task["id"], role),
    ).fetchone():
        reasons.append("Task role already assigned")
    observation = observe(agent, snapshots, failed=failed)
    if not observation["available"]:
        reasons.append(f"Unavailable: {observation['availability']}")
    eligible = not reasons
    if eligible:
        stage = {
            Role.PM: "Draft task",
            Role.CODER: "Recorded coder resuming"
            if task["state"] == "implementing"
            else "Approved coder for this revision",
            Role.REVIEWER: "Awaiting review; not a contributor",
        }[role]
        reasons = ["Role permitted", stage, "No active conflict", "Idle and input ready"]
    return {
        "id": agent_id,
        "provider": agent["provider"],
        "eligible": eligible,
        "quota": observation["quota"],
        "reasons": reasons,
    }


def recommend(
    task_id: str, role: Role, snapshots: tuple[AgentSnapshot, ...] | None, *, failed=False
) -> dict:
    recommended, excluded = [], []
    with read_registry(database_path()) as db:
        w = Workflow(db)
        task = w.task(task_id)
        for agent in db.execute("SELECT * FROM agents ORDER BY id"):
            item = eligibility(w, task, role, dict(agent), snapshots, failed=failed)
            (recommended if item["eligible"] else excluded).append(item)
    recommended.sort(key=lambda item: (item["quota"] != Quota.AVAILABLE, item["id"]))
    return {
        "task_id": task_id,
        "revision": task["revision"],
        "state": task["state"],
        "role": role,
        "notice": "No guarantee. Manual assignment rechecks eligibility and availability.",
        "order": "Confirmed available quota first, then agent ID ascending",
        "recommended": recommended,
        "excluded": excluded,
    }


def assign(task_id: str, role: Role, agent_id: str, reader: AgentReader) -> dict:
    # Do not hold a SQLite writer lock while waiting for the read-only adapter.
    snapshots = reader.list_agents()
    with registry(database_path()) as db:
        w = Workflow(db)
        task = w.task(task_id)
        agent = w.one("SELECT * FROM agents WHERE id=?", agent_id)
        result = eligibility(w, task, role, agent, snapshots)
        expect(result["eligible"], "; ".join(result["reasons"]))
        try:
            row = db.execute(
                """INSERT INTO role_assignments(id, task_id, revision, role, agent_id)
                   VALUES(?,?,?,?,?) RETURNING *""",
                (str(uuid4()), task_id, task["revision"], role, agent_id),
            ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise ValueError("Agent or task role already assigned") from exc
        w.event(
            task["project_id"],
            "assigned",
            task=task_id,
            role=role,
            agent=agent_id,
            assignment=row["id"],
            revision=task["revision"],
        )
        return dict(row)


def release(assignment_id: str) -> dict:
    with registry(database_path()) as db:
        w = Workflow(db)
        row = db.execute(
            """UPDATE role_assignments SET released_at=CURRENT_TIMESTAMP
               WHERE id=? AND released_at IS NULL RETURNING *""",
            (assignment_id,),
        ).fetchone()
        expect(row is not None, "Active assignment not found")
        task = w.task(row["task_id"])
        w.event(
            task["project_id"],
            "released",
            task=task["id"],
            role=row["role"],
            agent=row["agent_id"],
            assignment=row["id"],
            revision=row["revision"],
        )
        return dict(row)


def listing(task: str | None = None, history: bool = False) -> list[dict]:
    with registry(database_path()) as db:
        rows = db.execute(
            """SELECT a.*, t.project_id, t.state, t.revision AS current_revision
               FROM role_assignments a JOIN tasks t ON t.id=a.task_id
               WHERE (? IS NULL OR a.task_id=?) AND (? OR a.released_at IS NULL)
               ORDER BY a.rowid""",
            (task, task, history),
        )
        return [dict(row) for row in rows]
