"""Local, role-specific views of a checkpoint. No execution or delivery."""

import hashlib
import json
import sqlite3
from uuid import uuid4

from agentpilot import checkpoints
from agentpilot.pool import Role
from agentpilot.storage import database_path, read_registry, registry
from agentpilot.workflow import expect

# Only user-supplied summaries are stored. Project-wide decisions are not task-scoped.
FOCUS = {
    Role.PM: ("remaining", "decision", "prohibited", "limitations"),
    Role.CODER: ("completed", "changes", "decision", "remaining", "prohibited"),
    Role.REVIEWER: ("review_request", "changes", "verification", "limitations"),
}


def _approved_scope(db: sqlite3.Connection, project: str, task: str, context: dict):
    """Return historical implementation evidence, never an authorization to act."""
    approval = context["approval"]
    if approval["id"] is None:
        return None
    # The last request may be a later Git gate. Only consider an implementation
    # consumed before that gate, or one already approved at the time of capture.
    row = db.execute(
        """SELECT a.id, a.snapshot, a.fingerprint
           FROM approvals a JOIN approvals last ON last.task_id=a.task_id
             AND last.revision=a.revision
           WHERE a.task_id=? AND a.revision=? AND last.id=? AND a.action='implementation'
             AND ((a.id=last.id AND ? IN ('approved','consumed'))
                  OR (a.rowid<last.rowid AND a.status='consumed'))
           ORDER BY a.rowid DESC LIMIT 1""",
        (task, context["revision"], approval["id"], approval["status"]),
    ).fetchone()
    if not row or hashlib.sha256(row["snapshot"].encode()).hexdigest() != row["fingerprint"]:
        return None
    snapshot = json.loads(row["snapshot"])
    expected = {
        "project": project,
        "task": task,
        "revision": context["revision"],
        "scope": context["scope"],
        "action": "implementation",
    }
    if not isinstance(snapshot, dict) or any(snapshot.get(k) != v for k, v in expected.items()):
        return None
    return {"request_id": row["id"], "scope": context["scope"]}


def create(
    project: str,
    task: str,
    checkpoint: str,
    role: Role,
    *,
    changes=None,
    decision=None,
    verification=None,
    limitations=None,
    review_request=None,
    prohibited=None,
) -> dict:
    fields = {
        "changes": changes,
        "decision": decision,
        "verification": verification,
        "limitations": limitations,
        "review_request": review_request,
        "prohibited": prohibited,
    }
    notes = {k: checkpoints._note(v) if v is not None else None for k, v in fields.items()}
    with registry(database_path()) as db:
        saved = checkpoints._snapshot(db, project, task, checkpoint)
        current = checkpoints._current(db, project, task)
        expect(current["active"], "Inactive project")
        row = db.execute(
            """INSERT INTO handoffs
               (id,checkpoint_id,role,notes,created_revision,created_approval)
               VALUES(?,?,?,?,?,?) RETURNING id,checkpoint_id,role,created_utc""",
            (
                str(uuid4()),
                checkpoint,
                role,
                json.dumps(notes),
                current["revision"],
                json.dumps(current["approval"]),
            ),
        ).fetchone()
        return {
            **row,
            "approval_changed": saved["approval"] != current["approval"],
            "revision_changed": saved["revision"] != current["revision"],
        }


def history(project: str, task: str) -> list[dict]:
    with read_registry(database_path()) as db:
        checkpoints._current(db, project, task)
        rows = db.execute(
            """SELECT h.id,h.checkpoint_id,h.role,h.created_utc,
                      c.revision AS checkpoint_revision
               FROM handoffs h JOIN checkpoints c ON c.id=h.checkpoint_id
               WHERE c.project_id=? AND c.task_id=? ORDER BY h.seq DESC""",
            (project, task),
        )
        return [dict(row) for row in rows]


def show(project: str, task: str, handoff: str) -> dict:
    with read_registry(database_path()) as db:
        row = db.execute(
            """SELECT h.* FROM handoffs h JOIN checkpoints c ON c.id=h.checkpoint_id
               WHERE c.project_id=? AND c.task_id=? AND h.id=?""",
            (project, task, handoff),
        ).fetchone()
        expect(row is not None, "Handoff not found in this project and task")
        saved = checkpoints._snapshot(db, project, task, row["checkpoint_id"])
        current = checkpoints._current(db, project, task)
        created = json.loads(row["created_approval"])
        notes = {
            "completed": saved["notes"]["completed"],
            "remaining": saved["notes"]["next_step"],
            **json.loads(row["notes"]),
        }
        focus = {key: notes.pop(key) for key in FOCUS[Role(row["role"])]}
        changed = saved["approval"] != current["approval"] or created != current["approval"]
        revised = saved["revision"] != current["revision"] or (
            row["created_revision"] != current["revision"]
        )
        pending = current["approval"] if current["approval"]["status"] == "pending" else None
        return {
            "id": handoff,
            "role": row["role"],
            "created_utc": row["created_utc"],
            "read_only": True,
            "notice": "Reference only. Notes grant no authority or action.",
            "approval_changed": changed,
            "revision_changed": revised,
            "saved_approval_status_now": checkpoints.approval_status_now(
                db, task, saved["approval"]["id"]
            ),
            "warning": "Approval or revision changed. Check current status before proceeding."
            if changed or revised
            else None,
            "checkpoint": {
                "id": saved["id"],
                "project_id": project,
                "task_id": task,
                "revision": saved["revision"],
                "state": saved["state"],
                "goal": saved["goal"],
                "scope": saved["scope"],
                "approval": saved["approval"],
                "historical_implementation_approval": _approved_scope(db, project, task, saved),
            },
            "at_creation": {"revision": row["created_revision"], "approval": created},
            "current": {
                **current,
                "pending_request": pending,
                "implementation_approval_record": _approved_scope(db, project, task, current),
            },
            "user_notes": {"role_focus": focus, "additional": notes},
        }
