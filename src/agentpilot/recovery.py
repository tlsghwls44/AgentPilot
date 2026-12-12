"""Read-only interruption assessment. Inventory absence never proves a process exit."""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from typing import Literal

from agentpilot.agents import AgentSnapshot, Availability
from agentpilot.herdr import HerdrError
from agentpilot.pool import Role
from agentpilot.storage import database_path, read_registry
from agentpilot.workflow import Workflow, expect


@dataclass(frozen=True)
class RunIdentity:
    project_id: str
    task_id: str
    revision: int
    agent_id: str
    assignment_id: str
    approval_id: str
    checkpoint_id: str


@dataclass(frozen=True)
class RunObservation:
    """Only a reader with independent run-level evidence can return this type."""

    identity: RunIdentity
    state: Literal["running", "interrupted"]
    observed_at: float  # Local monotonic clock, measured during this observation.


Observation = RunObservation | tuple[AgentSnapshot, ...] | None
Observer = Callable[[], Observation]


def recovery_inputs(db: sqlite3.Connection, project: str, task_id: str):
    task = db.execute(
        """SELECT t.*, p.active FROM tasks t JOIN projects p ON p.id=t.project_id
           WHERE t.project_id=? AND t.id=?""",
        (project, task_id),
    ).fetchone()
    expect(task is not None, "Task not found in project")
    checkpoint = db.execute(
        """SELECT id,revision,state,approval_id,approval_action,approval_status,goal,scope
           FROM checkpoints WHERE project_id=? AND task_id=? ORDER BY seq DESC LIMIT 1""",
        (project, task_id),
    ).fetchone()
    assignment = db.execute(
        """SELECT r.id,r.agent_id,r.revision,a.alias,a.provider FROM role_assignments r
           JOIN agents a ON r.agent_id=a.id
           WHERE r.task_id=? AND r.role='coder' AND r.released_at IS NULL""",
        (task_id,),
    ).fetchone()
    approval = db.execute(
        """SELECT id,action,status,target FROM approvals WHERE task_id=? AND revision=?
           ORDER BY rowid DESC LIMIT 1""",
        (task_id, task["revision"]),
    ).fetchone()
    return task, checkpoint, assignment, approval


def recovery_risks(db, task, checkpoint, assignment, approval) -> list[str]:
    risks = []
    if not task["active"]:
        risks.append("inactive_project")
    if task["state"] != "implementing":
        risks.append("not_implementing")
    if not checkpoint:
        risks.append("missing_checkpoint")
    else:
        if (
            checkpoint["revision"] != task["revision"]
            or checkpoint["state"] != "implementing"
            or checkpoint["scope"] != task["scope"]
            or checkpoint["goal"] != task["title"]
        ):
            risks.append("stale_checkpoint")
        if (
            not approval
            or checkpoint["approval_id"] != approval["id"]
            or checkpoint["approval_action"] != "implementation"
            or checkpoint["approval_status"] != "consumed"
        ):
            risks.append("checkpoint_approval_mismatch")

    workflow = Workflow(db)
    if not approval:
        risks.append("missing_approval")
    elif (
        approval["action"] != "implementation"
        or approval["status"] != "consumed"
        or approval["target"] != task["coder"]
    ):
        risks.append("invalid_implementation_approval")
    else:
        # A consumed grant attests to the recorded start only. It is never reusable.
        try:
            workflow.check(workflow.approval(approval["id"]), "consumed", "implementing")
        except ValueError:
            risks.append("stale_approval")

    if not assignment:
        risks.append("missing_assignment")
    elif assignment["revision"] != task["revision"] or assignment["agent_id"] != task["coder"]:
        risks.append("assignment_mismatch")
    else:
        try:
            workflow.check_role(task, Role.CODER, task["coder"])
        except ValueError:
            risks.append("role_not_verified")
        # P06-1 did not store assignment IDs. Require the current reservation to
        # predate the recorded start, even if the same agent was later re-assigned.
        if (
            approval
            and not db.execute(
                """SELECT 1 FROM audit_events a JOIN audit_events r
               ON r.task_id=a.task_id AND r.project_id=a.project_id AND r.seq>a.seq
               WHERE a.task_id=? AND a.project_id=? AND a.event='assigned'
               AND json_extract(a.details,'$.assignment')=?
               AND r.event='recorded' AND json_extract(r.details,'$.approval')=?
               AND json_extract(r.details,'$.target')=?""",
                (
                    task["id"],
                    task["project_id"],
                    assignment["id"],
                    approval["id"],
                    task["coder"],
                ),
            ).fetchone()
        ):
            risks.append("assignment_not_bound_to_start")
    return risks


def _inventory(rows, assignment):
    if not assignment or not assignment["alias"]:
        return "no_evidence", "no_linked_coder"
    matches = [r for r in rows if r.alias == assignment["alias"]]
    if not matches:
        return "no_evidence", "agent_not_observed"
    if len(matches) != 1 or matches[0].provider != assignment["provider"]:
        return "ambiguous", "agent_identity_uncertain"
    state = matches[0].state
    if state == Availability.WORKING:
        return "agent_working", "agent_busy_task_unverified"
    return "inconclusive", f"agent_{state.value}_does_not_prove_exit"


def inspect_task(project: str, task_id: str, observer: Observer | None = None) -> dict:
    # Check scope before any optional observation. Do not hold a DB read lock
    # during an external query. Re-read the authoritative state afterwards.
    with read_registry(database_path()) as db:
        recovery_inputs(db, project, task_id)
    started = monotonic()
    evidence = None
    status, reason = "not_checked", "offline"
    if observer is not None:
        try:
            evidence = observer()
            status, reason = "no_evidence", "no_run_observation"
        except NotImplementedError:
            status, reason = "unsupported", "observer_unsupported"
        except HerdrError as exc:
            if str(exc) in {"unsupported_version", "unsupported_schema", "not_found"}:
                status, reason = "unsupported", "observer_unsupported"
            else:
                status, reason = "failed", "observation_failed"
        except OSError:
            status, reason = "failed", "observation_failed"
    finished = monotonic()
    with read_registry(database_path()) as db:
        task, cp, assignment, approval = recovery_inputs(db, project, task_id)
        risks = recovery_risks(db, task, cp, assignment, approval)
        if isinstance(evidence, RunObservation):
            if not (
                assignment and cp and approval and task["coder"]
            ) or evidence.identity != RunIdentity(
                project,
                task_id,
                task["revision"],
                task["coder"],
                assignment["id"],
                approval["id"],
                cp["id"],
            ):
                status, reason = "ambiguous", "run_identity_mismatch"
            elif (
                type(evidence.observed_at) not in (float, int)
                or not started <= evidence.observed_at <= finished
            ):
                status, reason = "inconclusive", "stale_observation"
            elif evidence.state == "running":
                status, reason = "running", "matched_running_execution"
            elif evidence.state == "interrupted":
                status, reason = "interrupted", "matched_interruption"
            else:
                status, reason = "inconclusive", "unknown_execution_state"
        elif isinstance(evidence, tuple):
            status, reason = _inventory(evidence, assignment)

        decision = "user_confirmation_required"
        if status == "interrupted" and not risks:
            decision = "manual_resume_review"
        elif status == "running" and not risks:
            decision = "do_not_resume"
        return {
            "project_id": project,
            "task_id": task_id,
            "revision": task["revision"],
            "task_state": task["state"],
            "checkpoint_id": cp["id"] if cp else None,
            "checkpoint_revision": cp["revision"] if cp else None,
            "checkpoint_approval_status": cp["approval_status"] if cp else None,
            "approval_status": approval["status"] if approval else None,
            "assignment_id": assignment["id"] if assignment else None,
            "observation": status,
            "decision": decision,
            "reasons": [reason, *risks],
            "read_only": True,
            "execution_authorized": False,
            "notice": "Assessment only. Never grants permission to resume or release a writer.",
        }
