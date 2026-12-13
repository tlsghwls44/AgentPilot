"""One-shot Claude window summary and offline rehearsal of a PM change."""

import json
from dataclasses import replace
from time import time

from agentpilot import checkpoints, quota
from agentpilot.agents import Quota
from agentpilot.mock import MockAdapter, QuotaScenario
from agentpilot.pool import Role, observe
from agentpilot.storage import database_path, read_registry
from agentpilot.workflow import Workflow, expect


def usage(payload, observed_at, now, event=None):
    """Receipt time is supplied separately. Percentages cannot authorize a switch."""
    limits = payload.get("rate_limits") if isinstance(payload, dict) else None
    windows = {}
    stale = type(observed_at) is not int or not 0 <= now - observed_at <= 60
    reset = False
    for name, duration in (("five_hour", 18000), ("seven_day", 604800)):
        window = limits.get(name) if isinstance(limits, dict) else None
        if not isinstance(window, dict):
            continue
        percent, end = window.get("used_percentage"), window.get("resets_at")
        if (
            type(percent) not in (int, float)
            or not 0 <= percent <= 100
            or type(end) is not int
            or end > now + duration
        ):
            continue
        reset |= end <= now
        windows[name] = {"used_percentage": percent, "resets_at": end}
    if event in ("login_expired", "blocked", "failure"):
        status = event
    elif len(windows) != 2:
        status = "missing"
    elif stale:
        status = "stale"
    elif reset:
        status = "reset"
    elif event == "exhausted" and any(w["used_percentage"] == 100 for w in windows.values()):
        status = "explicit_exhaustion"
    else:
        status = "unconfirmed"
    return {"windows": windows, "status": status}


def read_status(stream, observed_at):
    raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("Status input too large")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError("Invalid status input") from None
    return {
        **usage(data, observed_at, int(time())),
        "live_verified": False,
        "transfer_authorized": False,
    }


def latest(db, project, task):
    current = checkpoints._current(db, project, task)
    cp = checkpoints._snapshot(db, project, task, None)
    if not current["active"] or any(
        current[k] != cp[k] for k in ("revision", "goal", "scope", "state", "approval")
    ):
        return None
    return cp


def _pair(w, task, rows):
    options = {Role.PM: [], Role.CODER: []}
    for row in w.db.execute("""SELECT * FROM agents a WHERE NOT EXISTS (
        SELECT 1 FROM role_assignments r WHERE r.agent_id=a.id AND r.released_at IS NULL)
        ORDER BY a.id"""):
        agent = dict(row)
        view = observe(agent, rows)
        if not view["available"] or view["quota"] != Quota.AVAILABLE:
            continue
        item = next(r for r in rows if r.alias == agent["alias"])
        if (
            not item.pane_id
            or quota._shared(item, rows)
            or any(r.provider == item.provider and r.quota == Quota.EXHAUSTED for r in rows)
        ):
            continue
        for role, ids in options.items():
            try:
                w.check_role(task, role, agent["id"], assigning=True)
                if role == Role.PM:
                    w.independent(task["id"], agent["id"])
            except ValueError:
                continue
            ids.append(agent["id"])
    return next(((p, c) for p in options[Role.PM] for c in options[Role.CODER] if p != c), None)


def preview(project, task, handoff, source):
    # A simulated provider signal is separate from the status line payload.
    result = {
        "source": source,
        "simulated": source == "mock",
        "read_only": True,
        "execution_authorized": False,
        "transfer_authorized": False,
        "approval_inherited": False,
        "decision": "blocked",
        "reason": "no_verified_exhaustion",
    }
    if source != "mock":
        return result
    a, b, c = QuotaScenario().list_agents()
    rows, issue = quota._read(MockAdapter((a, b, replace(c, quota=Quota.AVAILABLE))))
    if issue:
        return dict(result, reason=issue)
    now = int(time())
    evidence = usage(
        {
            "rate_limits": {
                "five_hour": {"used_percentage": 100, "resets_at": now + 600},
                "seven_day": {"used_percentage": 30, "resets_at": now + 86400},
            }
        },
        now,
        now,
        a.quota.value,
    )
    result["usage"] = evidence
    if evidence["status"] != "explicit_exhaustion":
        return result
    with read_registry(database_path()) as db:
        w = Workflow(db)
        t = w.task(task)
        expect(t["project_id"] == project, "Task not found in project")
        cp = latest(db, project, task)
        if not cp or t["state"] != "draft" or cp["approval"]["id"] is not None:
            return dict(result, reason="checkpoint_or_approval_changed")
        h = db.execute(
            """SELECT * FROM handoffs WHERE checkpoint_id=? AND role='pm'
            ORDER BY seq DESC LIMIT 1""",
            (cp["id"],),
        ).fetchone()
        if (
            not h
            or h["id"] != handoff
            or h["created_revision"] != t["revision"]
            or json.loads(h["created_approval"]) != cp["approval"]
        ):
            return dict(result, reason="stale_or_missing_pm_handoff")
        held = db.execute(
            """SELECT r.*,a.alias,a.provider FROM role_assignments r
            JOIN agents a ON a.id=r.agent_id WHERE r.task_id=? AND r.released_at IS NULL""",
            (task,),
        ).fetchall()
        if (
            len(held) != 1
            or held[0]["role"] != "pm"
            or held[0]["revision"] != t["revision"]
            or held[0]["provider"] != "claude"
            or quota._source(held[0], rows) != (Quota.EXHAUSTED, None)
        ):
            return dict(result, reason="pm_unconfirmed")
        w.check_role(t, Role.PM, held[0]["agent_id"])
        pair = _pair(w, t, rows)
        if not pair:
            return dict(result, reason="no_distinct_available_pair")
        return dict(
            result,
            decision="manual_review_only",
            reason="synthetic_exhaustion",
            pm_candidate=pair[0],
            coder_candidate=pair[1],
            project_id=project,
            task_id=task,
            handoff_id=handoff,
            pm_notes={
                k: v
                for k, v in json.loads(h["notes"]).items()
                if k in ("decision", "limitations", "prohibited") and v
            },
            checkpoint_id=cp["id"],
            revision=t["revision"],
            goal=cp["goal"],
            scope=cp["scope"],
            **cp["notes"],
            required=[
                "confirm_stopped",
                "owner_confirm_change",
                "recheck_roles_and_availability",
                "new_implementation_approval",
            ],
        )
