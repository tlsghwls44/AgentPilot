"""One-shot quota evidence for a possible coder change. No execution or writes."""

from datetime import UTC, datetime
from time import monotonic

from agentpilot.agents import AgentReader, AgentSnapshot, Availability, Quota
from agentpilot.herdr import HerdrError
from agentpilot.pool import Role, observe
from agentpilot.recovery import recovery_inputs, recovery_risks
from agentpilot.storage import database_path, read_registry
from agentpilot.workflow import Workflow, expect


def _read(reader: AgentReader | None):
    if reader is None:
        return (), "not_checked"
    start = monotonic()
    try:
        rows = reader.list_agents()
    except (OSError, HerdrError):
        return (), "observation_failed"
    if monotonic() - start > 5:
        return (), "stale_observation"
    if not isinstance(rows, tuple) or not all(
        isinstance(r, AgentSnapshot)
        and isinstance(r.state, Availability)
        and isinstance(r.quota, Quota)
        and (r.provider is None or isinstance(r.provider, str))
        for r in rows
    ):
        return (), "invalid_observation"
    return rows, None


def _shared(item, rows):
    for field in ("pane_id", "terminal_id", "session_id"):
        value = getattr(item, field)
        if value and any(r is not item and getattr(r, field) == value for r in rows):
            return True
    return False


def _source(assignment, rows):
    if not assignment or not assignment["alias"]:
        return Quota.UNKNOWN, "unlinked_coder"
    matches = [r for r in rows if r.alias == assignment["alias"]]
    if not matches:
        return Quota.UNKNOWN, "unobserved_coder"
    if len(matches) != 1 or matches[0].provider != assignment["provider"]:
        return Quota.UNKNOWN, "ambiguous_coder"
    item = matches[0]
    if item.quota is Quota.EXHAUSTED:
        if _shared(item, rows):
            return Quota.EXHAUSTED, "shared_execution_identity"
        if item.state not in (Availability.IDLE, Availability.BLOCKED):
            return Quota.EXHAUSTED, "writer_active_or_uncertain"
        return Quota.EXHAUSTED, None
    if item.quota is Quota.AVAILABLE:
        return Quota.AVAILABLE, "quota_available"
    return Quota.UNKNOWN, "quota_unconfirmed"


def _alternative(w, task, agent, rows, exhausted):
    reasons = []
    try:
        w.check_role(task, Role.CODER, agent["id"], assigning=True)
    except ValueError:
        reasons.append("role_not_permitted")
    if agent["provider"] in exhausted:
        reasons.append("provider_exhausted")
    if agent["occupied"]:
        reasons.append("already_assigned")
    view = observe(agent, rows)
    if view["quota"] is not Quota.AVAILABLE:
        reasons.append("quota_not_available")
    if not view["available"]:
        reasons.append("not_idle_or_not_ready")
    else:
        # A second alias for an occupied pane/session is not a spare writer.
        item = next(r for r in rows if r.alias == agent["alias"])
        if _shared(item, rows):
            reasons.append("shared_execution_identity")
    return {
        "id": agent["id"],
        "provider": agent["provider"],
        "quota": view["quota"],
        "reasons": reasons or ["role_permitted", "unassigned", "idle_ready", "quota_available"],
    }, not reasons


def plan(project: str, task_id: str, checkpoint: str, reader: AgentReader | None = None):
    """Preview only. The original reservation and consumed grant are never transferable."""
    path = database_path()
    with read_registry(path) as db:
        _, _, original_assignment, _ = recovery_inputs(db, project, task_id)
        expect(
            db.execute(
                "SELECT 1 FROM checkpoints WHERE project_id=? AND task_id=? AND id=?",
                (project, task_id, checkpoint),
            ).fetchone(),
            "Checkpoint not found for this task",
        )
    rows, issue = _read(reader)
    observed = datetime.now(UTC).isoformat() if reader is not None else None
    with read_registry(path) as db:
        task, cp, assignment, approval = recovery_inputs(db, project, task_id)
        blockers = recovery_risks(db, task, cp, assignment, approval)
        if assignment != original_assignment:
            blockers.append("assignment_changed_during_observation")
        if not cp or cp["id"] != checkpoint:
            blockers.append("superseded_checkpoint")
        quota, reason = _source(assignment, rows)
        if issue or reason:
            blockers.append(issue or reason)
        exhausted = {r.provider for r in rows if r.quota is Quota.EXHAUSTED and r.provider}
        candidates, excluded = [], []
        if not blockers:
            w = Workflow(db)
            agents = db.execute(
                """SELECT a.*, r.id AS occupied FROM agents a
                LEFT JOIN role_assignments r ON r.agent_id=a.id AND r.released_at IS NULL
                WHERE a.id<>? ORDER BY a.id""",
                (task["coder"],),
            )
            for row in agents:
                item, possible = _alternative(w, task, dict(row), rows, exhausted)
                (candidates if possible else excluded).append(item)
            if not candidates:
                blockers.append("no_confirmed_alternative")
        return {
            "project_id": project,
            "task_id": task_id,
            "revision": task["revision"],
            "checkpoint_id": checkpoint,
            "coder": assignment["agent_id"] if assignment else None,
            "provider": assignment["provider"] if assignment else None,
            "assignment_id": assignment["id"] if assignment else None,
            "approval_status": approval["status"] if approval else None,
            "observed_at": observed,
            "quota": quota,
            "observation": issue or "received",
            "decision": "blocked" if blockers else "manual_review_only",
            "blockers": blockers,
            "candidates": candidates,
            "excluded": excluded,
            "required_before_transfer": [
                "confirm_previous_writer_stopped",
                "check_checkpoint_and_local_changes",
                "owner_confirm_release",
                "revise_task_and_obtain_new_target_approval",
                "recheck_quota_policy_and_reservations",
                "manually_assign_new_coder",
            ],
            "read_only": True,
            "execution_authorized": False,
            "transfer_authorized": False,
            "notice": "No live quota verification. Exhaustion does not prove interruption. "
            "No automatic fallback, paid API, approval reuse or transfer.",
        }
