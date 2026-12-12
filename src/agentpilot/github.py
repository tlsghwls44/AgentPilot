"""Offline GitHub evidence. No transport, authentication or remote actions."""

import json
import re
from dataclasses import dataclass, replace
from typing import Literal

from agentpilot.profiles import restricted
from agentpilot.storage import database_path, read_registry
from agentpilot.workflow import Workflow, expect

Source = Literal[
    "offline",
    "mock",
    "mock-failed",
    "mock-pending",
    "mock-missing",
    "mock-stale",
    "mock-public",
    "mock-error",
    "mock-no-pr",
]
REQUIRED = ("windows-3.12", "windows-3.13")


@dataclass(frozen=True)
class Target:
    repo: str
    head: str
    sha: str
    base: str = "main"
    pr: int | None = None

    def __post_init__(self):
        owner, _, name = self.repo.partition("/")
        expect(
            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,37}[a-zA-Z0-9])?", owner)
            and "--" not in owner
            and re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", name)
            and name not in (".", "..")
            and not name.lower().endswith(".git"),
            "Expected owner/repository",
        )
        expect(
            re.fullmatch(r"feature/[a-z0-9][a-z0-9_-]{0,79}", self.head)
            and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", self.base),
            "Invalid head or base",
        )
        expect(re.fullmatch("[0-9a-f]{40}", self.sha) and self.sha != "0" * 40, "Invalid SHA")
        expect(self.pr is None or (type(self.pr) is int and self.pr > 0), "Invalid PR")


@dataclass(frozen=True)
class Check:
    name: str
    repo: str
    sha: str
    status: str
    conclusion: str | None


@dataclass(frozen=True)
class Snapshot:
    """Normalized synthetic response, not a GitHub API payload."""

    repository: str
    private: bool | None
    writable: bool | None
    fresh: bool
    pull: Target | None
    pr_state: str
    checks: tuple[Check, ...]


def fixture(source: Source) -> Snapshot | None:
    if source in ("offline", "mock-error"):
        return None
    target = Target("sample/agentpilot", "feature/demo", "a" * 40, "main", 17)
    first, last = (
        Check(name, target.repo, target.sha, "completed", "success") for name in REQUIRED
    )
    example = Snapshot(target.repo, True, True, True, target, "open", (first, last))
    cases = {
        "mock": example,
        "mock-public": replace(example, private=False),
        "mock-stale": replace(example, fresh=False),
        "mock-failed": replace(example, checks=(first, replace(last, conclusion="failure"))),
        "mock-missing": replace(example, checks=(first,)),
        "mock-pending": replace(
            example, checks=(first, replace(last, status="in_progress", conclusion=None))
        ),
        "mock-no-pr": replace(example, pull=None, pr_state="absent", checks=()),
    }
    return cases[source]


def _checks(target, checks):
    # Only one complete, matching result per required job may count.
    if not isinstance(checks, tuple) or not all(isinstance(c, Check) for c in checks):
        return "unknown", ["invalid_checks"]
    issues = []
    seen = set()
    for check in checks:
        if check.repo != target.repo or check.sha != target.sha:
            issues.append("check_target_mismatch")
            continue
        if check.name in seen:
            issues.append("ambiguous_checks")
        seen.add(check.name)
        if check.status in ("queued", "in_progress") and check.conclusion is None:
            issues.append("check_pending")
        elif check.status != "completed":
            issues.append("unknown_check")
        elif check.conclusion in ("failure", "timed_out", "cancelled", "action_required"):
            issues.append("check_failed")
        elif check.conclusion != "success":
            issues.append("unknown_conclusion")
    if not set(REQUIRED).issubset(seen):
        issues.append("required_check_missing")
    if "check_failed" in issues:
        state = "failed"
    elif not issues:
        state = "passed"
    elif set(issues) == {"check_pending"}:
        state = "pending"
    else:
        state = "unknown"
    return state, sorted(set(issues))


def evaluate(target: Target, snapshot: Snapshot | None):
    result = {"repository": "unknown", "pr": "unknown", "ci": "unknown", "issues": []}
    if snapshot is None:
        return result
    if snapshot.fresh is not True:
        result["issues"].append("stale_response")
    elif snapshot.repository != target.repo:
        result["issues"].append("repository_mismatch")
    elif snapshot.private is not True:
        result["issues"].append(
            "not_private" if snapshot.private is False else "visibility_unknown"
        )
    else:
        result["repository"] = "private"
        if snapshot.writable is not True:
            result["issues"].append("write_not_confirmed")
        if snapshot.pull is None and snapshot.pr_state == "absent" and target.pr is None:
            result["pr"] = "absent"
            result["issues"].append("no_pr")
        elif snapshot.pull != target or target.pr is None:
            result["issues"].append("pr_target_unverified")
        elif snapshot.pr_state not in ("open", "draft", "closed", "merged"):
            result["issues"].append("pr_state_unknown")
        else:
            result["pr"] = snapshot.pr_state
            if snapshot.pr_state != "open":
                result["issues"].append("pr_not_open_for_review")
            result["ci"], issues = _checks(target, snapshot.checks)
            result["issues"].extend(issues)
    return result


def inspect(target: Target, source: Source = "offline"):
    evidence = evaluate(target, fixture(source))
    if source in ("offline", "mock-error"):
        evidence["issues"].append(
            "not_checked" if source == "offline" else "observation_failed"
        )
    return {
        "source": source,
        "simulated": source != "offline",
        "read_only": True,
        "remote_verified": False,
        "remote_actions_allowed": False,
        "live_status": "unknown",
        "evidence": evidence,
    }


def _recorded_commit(w, task, sha):
    # P03 manual Git records alone are not proof of a P08 commit.
    rows = w.db.execute(
        """SELECT a.id,a.target,json_extract(e.details,'$.commit') AS oid
        FROM approvals a JOIN audit_events e ON e.task_id=a.task_id
        AND json_extract(e.details,'$.approval')=a.id
        WHERE e.project_id=? AND e.event='git_committed' AND a.task_id=?
        AND a.revision=? AND a.action='commit' AND a.status='consumed'""",
        (task["project_id"], task["id"], task["revision"]),
    ).fetchall()
    if len(rows) != 1:
        return False
    row = rows[0]
    if not (
        row["oid"] == sha
        and row["target"] == task["artifact"]
        and re.fullmatch("local-git-v1:[a-f0-9]{64}", row["target"])
    ):
        return False
    try:
        w.check(w.approval(row["id"]), "consumed", task["state"])
    except ValueError:
        return False
    return True


def plan(project: str, task_id: str, target: Target, source: Source = "offline"):
    with read_registry(database_path()) as db:
        w = Workflow(db)
        task = w.task(task_id)
        expect(task["project_id"] == project, "Wrong project")
        settings = json.loads(w.active(project)["settings"])
        blockers = []
        if (
            restricted()
            or settings.get("workflow") != "remote"
            or settings.get("git_policy") != "write"
        ):
            blockers.append("remote_policy_disabled")
        matched = _recorded_commit(w, task, target.sha)
        if not matched:
            blockers.append("local_commit_unverified")
        stage = {"committed": "push", "pushed": "pr", "pr_open": "merge"}.get(task["state"])
        if stage is None:
            blockers.append("workflow_not_at_remote_gate")
        report = inspect(target, source)
        evidence = report["evidence"]
        blockers.extend(evidence["issues"])
        if stage == "pr" and evidence["pr"] != "absent":
            blockers.append("rule_out_existing_pr")
        if stage == "merge":
            if target.pr is None:
                blockers.append("pr_number_required")
            if evidence["pr"] != "open" or evidence["ci"] != "passed":
                blockers.append("open_pr_and_passing_checks_required")
        return {
            **report,
            "recorded_commit_matches": matched,
            "local_refs_checked": False,
            "task_state": task["state"],
            "next_gate": stage,
            "decision": "blocked",
            "blockers": [*blockers, "live_target_unverified", "remote_execution_disabled"],
            "requires": [
                "verify_private_repository_and_permissions",
                "recheck_local_and_remote_refs",
                "review_pr_and_required_checks",
                "separate_owner_approval_per_action",
            ],
            "approval_consumed": False,
        }
