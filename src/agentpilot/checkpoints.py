"""Explicit, task-scoped snapshots. Restoration is a read-only comparison."""

import json
import sqlite3
from pathlib import Path
from uuid import uuid4

from agentpilot import git_snapshot
from agentpilot.profiles import restricted
from agentpilot.storage import database_path, read_registry, registry
from agentpilot.workflow import expect


def _note(value: str) -> str:
    value = value.strip()
    expect(
        0 < len(value) <= 1000 and value.isprintable(),
        "Use a short, non-empty, single-line note (max 1000 characters)",
    )
    return value


def _current(db: sqlite3.Connection, project: str, task: str) -> dict:
    row = db.execute(
        """SELECT p.active, t.title AS goal, t.scope, t.revision, t.state
           FROM tasks t JOIN projects p ON p.id=t.project_id
           WHERE t.project_id=? AND t.id=?""",
        (project, task),
    ).fetchone()
    expect(row is not None, "Task not found in project")
    approval = db.execute(
        """SELECT id, action, status FROM approvals WHERE task_id=? AND revision=?
           ORDER BY rowid DESC LIMIT 1""",
        (task, row["revision"]),
    ).fetchone()
    return {
        **row,
        "active": bool(row["active"]),
        "approval": dict(approval)
        if approval
        else {"id": None, "action": None, "status": "none"},
    }


def _project(db, project):
    return db.execute("SELECT path,git_marker FROM projects WHERE id=?", (project,)).fetchone()


def save(
    project: str, task: str, completed: str, next_step: str, worktree: Path | None = None
) -> dict:
    completed, next_step = _note(completed), _note(next_step)
    expect(worktree is None or not restricted(), "Git disabled for this profile")
    with registry(database_path()) as db:
        current = _current(db, project, task)
        expect(current["active"], "Inactive project")
        approval = current["approval"]
        row = db.execute(
            """INSERT INTO checkpoints (
                  id, project_id, task_id, revision, goal, scope, state,
                  approval_id, approval_action, approval_status, completed, next_step
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               RETURNING id, project_id, task_id, revision, saved_utc""",
            (
                str(uuid4()),
                project,
                task,
                current["revision"],
                current["goal"],
                current["scope"],
                current["state"],
                approval["id"],
                approval["action"],
                approval["status"],
                completed,
                next_step,
            ),
        ).fetchone()
        result = dict(row)
        if worktree is not None:
            try:
                baseline = git_snapshot.observe(_project(db, project), worktree)
            except git_snapshot.Unavailable as exc:
                raise ValueError(f"Git baseline unavailable: {exc}") from None
            db.execute(
                "INSERT INTO git_baselines VALUES (?,?)", (row["id"], json.dumps(baseline))
            )
            result["git_baseline"] = True
        return result


def compare_git(project: str, task: str, checkpoint: str, worktree: Path) -> dict:
    report = {
        "read_only": True,
        "execution_authorized": False,
        "decision": "user_confirmation_required",
        "interruption": "not_checked",
        "comparison": "unknown",
    }
    with read_registry(database_path()) as db:
        current = _current(db, project, task)
        latest = _snapshot(db, project, task, None)
        expect(
            latest["id"] == checkpoint
            or db.execute(
                "SELECT 1 FROM checkpoints WHERE project_id=? AND task_id=? AND id=?",
                (project, task, checkpoint),
            ).fetchone(),
            "No matching checkpoint",
        )
        if (
            latest["id"] != checkpoint
            or not current["active"]
            or any(
                current[k] != latest[k]
                for k in ("revision", "goal", "scope", "state", "approval")
            )
        ):
            return {**report, "reason": "stale_checkpoint"}
        row = db.execute(
            "SELECT snapshot FROM git_baselines WHERE checkpoint_id=?", (checkpoint,)
        ).fetchone()
        if not row:
            return {**report, "reason": "missing_baseline"}
        try:
            saved = json.loads(row[0])
            if not git_snapshot.valid_baseline(saved):
                raise ValueError
        except (ValueError, TypeError, RecursionError):
            return {**report, "reason": "invalid_baseline"}
        try:
            now = git_snapshot.observe(_project(db, project), worktree, saved["scope"])
        except git_snapshot.Unavailable as exc:
            return {**report, "reason": str(exc)}
        changed = [k for k in now if saved[k] != now[k]]
        return {
            **report,
            "comparison": "changed" if changed else "observed_match",
            "changed": changed,
            "approval_status": current["approval"]["status"],
            "baseline": _summary(saved),
            "current": _summary(now),
            "notice": "Check interruption, assignment and approval separately.",
        }


def _summary(snapshot):
    return {
        "head": snapshot["head"],
        "branch_id": snapshot["branch"],
        **{k: snapshot[k][0] for k in ("staged", "unstaged", "untracked")},
    }


def history(project: str, task: str) -> list[dict]:
    with read_registry(database_path()) as db:
        _current(db, project, task)
        rows = db.execute(
            """SELECT id, project_id, task_id, revision, saved_utc, state, approval_status
               FROM checkpoints WHERE project_id=? AND task_id=? ORDER BY seq DESC""",
            (project, task),
        )
        return [dict(row) for row in rows]


def _snapshot(db, project: str, task: str, checkpoint: str | None) -> dict:
    row = db.execute(
        """SELECT id, project_id, task_id, revision, saved_utc, goal, scope, state,
                  approval_id, approval_action, approval_status, completed, next_step
           FROM checkpoints WHERE project_id=? AND task_id=? AND (? IS NULL OR id=?)
           ORDER BY seq DESC LIMIT 1""",
        (project, task, checkpoint, checkpoint),
    ).fetchone()
    expect(row is not None, "No matching checkpoint for this project and task")
    saved = dict(row)
    saved["approval"] = {k: saved.pop("approval_" + k) for k in ("id", "action", "status")}
    saved["notes"] = {k: saved.pop(k) for k in ("completed", "next_step")}
    saved["historical_only"] = True
    return saved


def show(project: str, task: str, checkpoint: str) -> dict:
    with read_registry(database_path()) as db:
        return _snapshot(db, project, task, checkpoint)


def approval_status_now(db, task: str, approval_id: str | None) -> str | None:
    row = db.execute(
        "SELECT status FROM approvals WHERE task_id=? AND id=?", (task, approval_id)
    ).fetchone()
    return row["status"] if row else None


def restore(project: str, task: str, checkpoint: str | None = None) -> dict:
    with read_registry(database_path()) as db:
        saved = _snapshot(db, project, task, checkpoint)
        current = _current(db, project, task)
        changed = saved["approval"] != current["approval"]
        return {
            "read_only": True,
            "notice": "Historical notes only. No authorization, execution or session resume.",
            "approval_changed": changed,
            "warning": "Approval changed. Check the current record before continuing."
            if changed
            else None,
            "saved_approval_status_now": approval_status_now(db, task, saved["approval"]["id"]),
            "revision_changed": saved["revision"] != current["revision"],
            "state_changed": saved["state"] != current["state"],
            "current": current,
            "saved": saved,
        }
