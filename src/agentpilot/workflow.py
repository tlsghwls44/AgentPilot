"""Transactional workflow records. No agent, shell or Git execution."""

import hashlib
import json
import sqlite3
import unicodedata
from uuid import uuid4

from agentpilot.pool import Role
from agentpilot.profiles import restricted

# Required prior state and resulting state when an approved action is recorded.
GATES = {
    "implementation": ("draft", "implementing"),
    "commit": ("verified", "committed"),
    "push": ("committed", "pushed"),
    "pr": ("pushed", "pr_open"),
    "merge": ("pr_open", "completed"),
}


def required(text: str) -> str:
    value = text.strip()
    if not value or not value.isprintable():
        raise ValueError("Expected non-empty printable text")
    return value


def identity(name: str) -> str:
    return required(unicodedata.normalize("NFKC", name)).casefold()


def expect(condition, message="Invalid workflow transition"):
    if not condition:
        raise ValueError(message)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


class Workflow:
    def __init__(self, conn: sqlite3.Connection):
        self.db = conn

    def one(self, sql, *args):
        row = self.db.execute(sql, args).fetchone()
        expect(row is not None, "Record not found")
        return dict(row)

    def event(self, project, event, *, task=None, actor="operator", **details):
        self.db.execute(
            """INSERT INTO audit_events(project_id,task_id,event,actor,details)
               VALUES(?,?,?,?,?)""",
            (project, task, event, actor, encode(details)),
        )

    def active(self, project):
        row = self.one("SELECT * FROM projects WHERE id=?", project)
        expect(row["active"], "Inactive project")
        return row

    def records(self, project, kind):
        self.one("SELECT id FROM projects WHERE id=?", project)
        queries = {
            "tasks": "SELECT * FROM tasks WHERE project_id=? ORDER BY rowid",
            "decisions": "SELECT * FROM decisions WHERE project_id=? ORDER BY rowid",
            "audit": "SELECT * FROM audit_events WHERE project_id=? ORDER BY seq",
            "approvals": """SELECT a.* FROM approvals a JOIN tasks t ON a.task_id=t.id
                            WHERE t.project_id=? ORDER BY a.rowid""",
        }
        rows = [dict(r) for r in self.db.execute(queries[kind], (project,))]
        for row in rows:
            for key in ("snapshot", "details"):
                if key in row:
                    row[key] = json.loads(row[key])
        return rows

    def decision(self, project, summary, rationale):
        self.active(project)
        key = str(uuid4())
        self.db.execute(
            "INSERT INTO decisions(id,project_id,summary,rationale) VALUES(?,?,?,?)",
            (key, project, required(summary), required(rationale)),
        )
        self.event(project, "decision_recorded", decision=key)
        return self.one("SELECT * FROM decisions WHERE id=?", key)

    def create(self, project, title, scope):
        self.active(project)
        key = str(uuid4())
        self.db.execute(
            "INSERT INTO tasks(id,project_id,title,scope) VALUES(?,?,?,?)",
            (key, project, required(title), required(scope)),
        )
        self.event(project, "created", task=key, state="draft")
        return self.task(key)

    def task(self, key):
        return self.one("SELECT * FROM tasks WHERE id=?", key)

    def move(self, task, state, event, *, actor="operator", **details):
        key = task["id"]
        self.db.execute("UPDATE tasks SET state=? WHERE id=?", (state, key))
        self.event(
            task["project_id"],
            event,
            task=key,
            actor=actor,
            previous=task["state"],
            state=state,
            revision=task["revision"],
            **details,
        )
        return self.task(key)

    def reset(self, task, reason, scope):
        expect(task["state"] != "completed")
        scope = required(scope)
        invalidated = self.db.execute(
            """UPDATE approvals SET status='invalidated' WHERE task_id=?
               AND status IN ('pending','approved') RETURNING id""",
            (task["id"],),
        ).fetchall()
        self.db.execute(
            """UPDATE tasks SET scope=?,revision=revision+1,coder=NULL,artifact=NULL
               WHERE id=?""",
            (scope, task["id"]),
        )
        return self.move(
            task,
            "draft",
            "reset",
            reason=reason,
            invalidated=[r["id"] for r in invalidated],
            prior_scope=task["scope"],
            new_scope=scope,
            next_revision=task["revision"] + 1,
            prior_artifact=task["artifact"],
            prior_coder=task["coder"],
        )

    def revise(self, key, scope):
        task = self.task(key)
        self.active(task["project_id"])
        return self.reset(task, "scope revised", scope)

    def policy_changed(self, project):
        rows = self.db.execute(
            "SELECT * FROM tasks WHERE project_id=? AND state!='completed'", (project,)
        ).fetchall()
        for task in rows:
            self.reset(task, "project policy or availability changed", task["scope"])
        self.event(project, "policy_or_availability_changed")

    def snapshot(self, task, action, target):
        project = self.active(task["project_id"])
        settings = json.loads(project["settings"])
        if action != "implementation":
            expect(not restricted(), "Git actions disabled for this profile")
            expect(
                settings.get("git_policy", "read-only") == "write",
                "Explicit git_policy=write required",
            )
            if action != "commit":
                expect(settings.get("workflow") == "remote", "Remote workflow disabled")
        data = encode(
            {
                "task": task["id"],
                "revision": task["revision"],
                "title": task["title"],
                "scope": task["scope"],
                "project": project["id"],
                "path": project["path"],
                "policy": settings,
                "action": action,
                "target": target,
                "artifact": task["artifact"],
            }
        )
        return data, hashlib.sha256(data.encode()).hexdigest()

    def request(self, key, action, target):
        task = self.task(key)
        expect(action in GATES and task["state"] == GATES[action][0])
        target = required(target)
        if action == "implementation":
            target = identity(target)
        elif action == "commit" and (
            target.startswith("local-git-v1:")
            or (task["artifact"] or "").startswith("local-git-v1:")
        ):
            expect(target == task["artifact"], "Commit target must match the reviewed plan")
        snapshot, digest = self.snapshot(task, action, target)
        approval = str(uuid4())
        self.db.execute(
            """INSERT INTO approvals(id,task_id,revision,action,target,snapshot,fingerprint)
               VALUES(?,?,?,?,?,?,?)""",
            (approval, key, task["revision"], action, target, snapshot, digest),
        )
        self.move(task, "pending", "requested", approval=approval, action=action)
        return self.approval(approval)

    def approval(self, key):
        row = self.one("SELECT * FROM approvals WHERE id=?", key)
        row["snapshot"] = json.loads(row["snapshot"])
        return row

    def check(self, approval, status, state):
        expect(approval["status"] == status, "Approval unavailable or already used")
        task = self.task(approval["task_id"])
        expect(task["state"] == state)
        snapshot, digest = self.snapshot(task, approval["action"], approval["target"])
        expect(
            digest == approval["fingerprint"] and snapshot == encode(approval["snapshot"]),
            "Stale approval, revise the task",
        )
        return task

    def resolve(self, key, *, approve: bool, reason: str):
        approval = self.approval(key)
        task = self.check(approval, "pending", "pending")
        status = "approved" if approve else "rejected"
        self.db.execute(
            """UPDATE approvals SET status=?,reason=?,decided_at=CURRENT_TIMESTAMP
               WHERE id=?""",
            (status, required(reason), key),
        )
        state = "ready" if approve else GATES[approval["action"]][0]
        self.move(task, state, status, actor="owner", approval=key)
        return self.approval(key)

    def check_role(self, task, role, agent_id, *, assigning=False):
        settings = json.loads(self.active(task["project_id"])["settings"])
        expect(isinstance(settings, dict), "Invalid project policy")
        allowed = settings.get("roles", {})
        expect(isinstance(allowed, dict), "Invalid project roles")
        expect(not allowed or allowed.get(role) == agent_id, "Project role not allowed")
        agent = self.db.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
        if not agent:
            # Preserve manual P03 records for tasks that never used the pool.
            managed = self.db.execute(
                """SELECT 1 FROM role_assignments WHERE task_id=?
                   UNION ALL SELECT 1 FROM agents WHERE alias=?""",
                (task["id"], agent_id),
            ).fetchone()
            expect(not assigning and not allowed and not managed, "Registered agent required")
            return
        roles = json.loads(agent["roles"])
        expect(isinstance(roles, list) and role in roles, "Agent role not allowed")
        if not assigning:
            current = self.db.execute(
                """SELECT 1 FROM role_assignments WHERE task_id=? AND revision=? AND role=?
                   AND agent_id=? AND released_at IS NULL""",
                (task["id"], task["revision"], role, agent_id),
            ).fetchone()
            expect(current, "Matching active assignment required")

    def independent(self, key, reviewer):
        contributor = self.db.execute(
            """SELECT 1 FROM contributors WHERE task_id=? AND
               (identity=? OR identity=(SELECT alias FROM agents WHERE id=?))""",
            (key, reviewer, reviewer),
        ).fetchone()
        expect(not contributor, "A contributor cannot independently review this task")

    def record(self, key, *, local_commit=None):
        approval = self.approval(key)
        task = self.check(approval, "approved", "ready")
        action = approval["action"]
        target = approval["target"]
        if action == "commit" and target.startswith("local-git-v1:"):
            expect(local_commit is not None, "Use git commit for an approved local plan")
            self.event(
                task["project_id"],
                "git_committed",
                task=task["id"],
                approval=key,
                commit=local_commit,
            )
        if action == "implementation":
            self.check_role(task, Role.CODER, target)
            self.db.execute(
                "INSERT OR IGNORE INTO contributors VALUES(?,?)", (task["id"], target)
            )
            self.db.execute("UPDATE tasks SET coder=? WHERE id=?", (target, task["id"]))
        self.db.execute("UPDATE approvals SET status='consumed' WHERE id=?", (key,))
        return self.move(
            task, GATES[action][1], "recorded", approval=key, action=action, target=target
        )

    def submit(self, key, artifact):
        task = self.task(key)
        self.active(task["project_id"])
        expect(task["state"] == "implementing")
        self.check_role(task, Role.CODER, task["coder"])
        self.db.execute("UPDATE tasks SET artifact=? WHERE id=?", (required(artifact), key))
        return self.move(
            task, "waiting_review", "submitted", actor=task["coder"], artifact=artifact
        )

    def review(self, key, reviewer, artifact, *, passed: bool, reason: str):
        task = self.task(key)
        self.active(task["project_id"])
        expect(task["state"] == "waiting_review")
        expect(task["artifact"] == required(artifact), "Review artifact has changed")
        reviewer = identity(reviewer)
        self.independent(key, reviewer)
        self.check_role(task, Role.REVIEWER, reviewer)
        reviewed = self.move(
            task,
            "verified" if passed else "rework",
            "reviewed",
            actor=reviewer,
            artifact=artifact,
            passed=passed,
            reason=required(reason),
        )
        if not passed:
            return self.reset(reviewed, "review requested changes", task["scope"])
        return reviewed

    def finish(self, key):
        task = self.task(key)
        settings = json.loads(self.active(task["project_id"])["settings"])
        expect(settings.get("workflow", "local") == "local", "Local workflow required")
        expect(task["state"] in ("verified", "committed"))
        return self.move(task, "completed", "finished")
