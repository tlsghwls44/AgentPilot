"""Read one registry snapshot. Only the explicit PM view includes planning text."""

import hashlib
import json
from datetime import UTC, datetime
from uuid import UUID

from agentpilot import pm
from agentpilot.pool import Provider, Role
from agentpilot.profiles import current
from agentpilot.storage import database_path, read_registry
from agentpilot.workflow import GATES, Workflow, expect

STATES = {
    "draft": "초안",
    "pending": "승인 대기",
    "ready": "승인 기록",
    "implementing": "구현 단계",
    "waiting_review": "검토 대기",
    "verified": "검토 통과",
    "committed": "커밋 기록",
    "pushed": "푸시 기록",
    "pr_open": "PR 기록",
    "completed": "완료",
    "unknown": "단계 미확인",
}
ACTIONS = {
    "implementation": "구현",
    "commit": "커밋",
    "push": "푸시",
    "pr": "PR",
    "merge": "병합",
}
REASONS = {
    "inactive": "비활성 프로젝트",
    "approval_unverified": "승인 근거 재확인",
    "git_unresolved": "커밋 결과 대조 필요",
    "stale_assignment": "이전 버전 배정 확인",
    "writer_mismatch": "구현자 배정 불일치",
    "writer_unreserved": "구현자 배정 기록 없음",
    "reservation_left": "남은 배정 확인",
    "unknown_state": "작업 기록 확인",
    "owner": "소유자 승인 필요",
    "review": "독립 검토 필요",
    "draft": "구현 범위·승인 요청 확인",
    "ready": "승인 후 후속 기록 대기",
    "implementing": "실제 실행 여부 미확인",
    "verified": "완료·커밋 절차 확인",
    "committed": "완료·원격 정책 확인",
    "remote": "원격 상태 미확인",
    "completed": "작업 완료 기록",
}


def _identifier(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError:
        # Legacy identifiers may be arbitrary user text.
        return hashlib.sha256(value.encode()).hexdigest()[:32]


def _approval(w, task):
    row = w.db.execute(
        """SELECT id,action,status FROM approvals
        WHERE task_id=? AND revision=? ORDER BY rowid DESC LIMIT 1""",
        (task["id"], task["revision"]),
    ).fetchone()
    state = task["state"]
    expected = {"pending": "pending", "ready": "approved"}.get(state)
    if not row:
        return {"action": None, "status": "missing" if expected else "none"}
    action = row["action"] if row["action"] in GATES else "unknown"
    status = row["status"]
    if status not in ("approved", "pending", "invalidated", "rejected", "consumed"):
        status = "unverified"
    if expected or status in ("approved", "pending"):
        try:
            expect(expected == status and action in GATES)
            w.check(w.approval(row["id"]), status, state)
        except ValueError:
            status = "unverified"
    return {"action": action, "status": status}


def _task(w, project, task, unresolved, view):
    approval = _approval(w, task)
    state = task["state"] if task["state"] in STATES else "unknown"
    rows = w.db.execute(
        """SELECT r.role,r.revision,r.agent_id,a.provider
        FROM role_assignments r LEFT JOIN agents a ON a.id=r.agent_id
        WHERE r.task_id=? AND r.released_at IS NULL ORDER BY r.role""",
        (task["id"],),
    ).fetchall()
    agents = [
        {
            "role": r["role"] if r["role"] in set(Role) else "unknown",
            "provider": r["provider"] if r["provider"] in set(Provider) else "unknown",
            "revision_matches": r["revision"] == task["revision"],
            **({"agent": _plain(r["agent_id"])} if view == "roles" else {}),
            "execution": "unknown",
            "quota": "unknown",
        }
        for r in rows
    ]
    reasons = []
    if not project["active"] and state != "completed":
        reasons.append("inactive")
    if state == "unknown":
        reasons.append("unknown_state")
    if approval["status"] in ("missing", "unverified"):
        reasons.append("approval_unverified")
    if task["id"] in unresolved:
        reasons.append("git_unresolved")
    if any(not a["revision_matches"] for a in agents):
        reasons.append("stale_assignment")
    coder = next((r for r in rows if r["role"] == "coder"), None)
    if state == "implementing":
        if not coder:
            reasons.append("writer_unreserved")
        elif coder["agent_id"] != task["coder"]:
            reasons.append("writer_mismatch")
    if (state == "completed" and rows) or (
        coder and state in ("waiting_review", "verified", "committed")
    ):
        reasons.append("reservation_left")
    attention = bool(reasons)
    if not reasons:
        reason = {
            "pending": "owner",
            "waiting_review": "review",
            "pushed": "remote",
            "pr_open": "remote",
        }.get(state, state)
        reasons.append(reason)
    return {
        "id": _identifier(task["id"]),
        "revision": int(task["revision"]),
        "state": state,
        "approval": approval,
        "reservations": agents,
        "attention": attention,
        "reasons": reasons,
    }


def _plain(value):
    return "".join(c if c.isprintable() else " " for c in value)


def _planning(db, project, row, task, detail):
    state = task["state"]
    group = (
        "done"
        if state == "completed"
        else "todo"
        if state in ("draft", "pending", "ready") and not row["coder"]
        else "progress"
    )
    task.update(title=_plain(row["title"]), group=group)
    if not detail:
        return
    task["scope"] = _plain(row["scope"])
    task["next_source"] = "suggestion"
    task["next_step"] = " / ".join(REASONS[r] for r in task["reasons"])
    if state == "completed" or task["approval"]["status"] in ("unverified", "missing"):
        return
    try:
        cp = pm.latest(db, project, row["id"])
    except ValueError:
        return
    if not cp:
        return
    task.update(next_source="checkpoint", next_step=_plain(cp["notes"]["next_step"]))
    h = db.execute(
        """SELECT created_approval,created_revision,notes FROM handoffs
        WHERE checkpoint_id=? AND role='pm' ORDER BY seq DESC LIMIT 1""",
        (cp["id"],),
    ).fetchone()
    if (
        h
        and h["created_revision"] == cp["revision"]
        and json.loads(h["created_approval"]) == cp["approval"]
    ):
        notes = json.loads(h["notes"])
        task["pm_notes"] = {
            k: _plain(notes[k])
            for k in ("decision", "limitations", "prohibited")
            if notes.get(k)
        }


def _project(w, project, view, detail):
    key = project["id"]
    unresolved = {
        r[0]
        for r in w.db.execute(
            """SELECT a.task_id FROM audit_events a
        WHERE a.project_id=? AND a.event='git_attempt' AND NOT EXISTS (
        SELECT 1 FROM audit_events b WHERE b.task_id=a.task_id AND b.project_id=a.project_id
        AND b.event='git_committed'
        AND json_extract(b.details,'$.approval')=json_extract(a.details,'$.approval'))""",
            (key,),
        )
    }
    tasks = []
    extra = {}
    if view == "pm":
        extra["name"] = _plain(project["name"])
        extra["last_activity"] = w.db.execute(
            """SELECT MAX(stamp) FROM (
            SELECT created_at stamp FROM projects WHERE id=?
            UNION ALL SELECT created_at FROM audit_events WHERE project_id=?
            UNION ALL SELECT saved_utc FROM checkpoints WHERE project_id=?
            UNION ALL SELECT created_utc FROM handoffs h JOIN checkpoints c
            ON c.id=h.checkpoint_id WHERE c.project_id=?
            UNION ALL SELECT created_at FROM decisions WHERE project_id=?)""",
            (key,) * 5,
        ).fetchone()[0]
        if detail:
            extra["decisions"] = [
                {k: _plain(v) for k, v in dict(d).items()}
                for d in w.db.execute(
                    """SELECT summary,rationale,created_at FROM decisions WHERE project_id=?
                ORDER BY rowid DESC LIMIT 5""",
                    (key,),
                )
            ]
    for t in w.db.execute(
        """SELECT id,revision,state,coder,title,scope FROM tasks
           WHERE project_id=? ORDER BY rowid""",
        (key,),
    ):
        item = _task(w, project, t, unresolved, view)
        if view == "pm":
            _planning(w.db, key, t, item, detail)
        tasks.append(item)
    tasks.sort(
        key=lambda t: (
            not t["attention"],
            t["state"] != "pending",
            t["state"] != "waiting_review",
            t["state"] == "completed",
        )
    )
    return {
        **extra,
        "id": _identifier(key),
        "active": bool(project["active"]),
        "priority": int(project["priority"]),
        "total": len(tasks),
        "completed": sum(t["state"] == "completed" for t in tasks),
        "pending": sum(t["approval"]["status"] == "pending" for t in tasks),
        "review": sum(t["state"] == "waiting_review" for t in tasks),
        "attention": sum(t["attention"] for t in tasks),
        "reserved": sum(len(t["reservations"]) for t in tasks),
        "tasks": tasks,
    }


def snapshot(project: str | None = None, view="default", *, detail=False):
    path = database_path()
    projects = []
    if path.exists():
        with read_registry(path) as db:
            w = Workflow(db)
            rows = db.execute(
                """SELECT id,priority,active,name FROM projects
                WHERE (? IS NULL OR id=?) ORDER BY active DESC,priority DESC,id""",
                (project, project),
            )
            projects = [_project(w, p, view, detail or project is not None) for p in rows]
            if view == "pm":
                for p in projects:
                    p["owner_queue"] = [
                        {
                            "id": t["id"],
                            "revision": t["revision"],
                            "action": t["approval"]["action"],
                        }
                        for t in p["tasks"]
                        if t["approval"]["status"] == "pending"
                    ]
                    for t in p["tasks"]:
                        del t["reservations"]
            elif view == "roles":
                for p in projects:
                    for task in p["tasks"]:
                        for a in task["reservations"]:
                            a["availability"] = "unknown"
    if project is not None and not projects:
        raise LookupError
    return {
        "view": view,
        "read_only": True,
        "profile": current(),
        "source": "local",
        "read_at": datetime.now(UTC).isoformat(),
        "execution": "unknown",
        "quota": "unknown",
        "remote": "unknown",
        "projects": projects,
    }
