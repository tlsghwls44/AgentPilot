"""Approved linked-worktree commits. No staging, network or automatic retry."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from agentpilot import git_snapshot as git
from agentpilot.git_snapshot import require
from agentpilot.profiles import restricted
from agentpilot.storage import database_path, local_path, read_registry, registry
from agentpilot.workflow import Workflow


@dataclass(frozen=True)
class Scope:
    project: str
    task: str
    repo: Path
    worktree: Path
    branch: str
    files: tuple[str, ...]
    message: str


def _task(w, spec, *, in_progress=False):
    project = w.active(spec.project)
    task = w.task(spec.task)
    require(task["project_id"] == spec.project, "wrong_project")
    require(json.loads(project["settings"]).get("git_policy") == "write", "write_not_allowed")
    require(project["git_marker"] and spec.repo.is_absolute() and spec.worktree.is_absolute())
    require(local_path(spec.worktree) == Path(project["path"]), "wrong_worktree")
    conflict = w.db.execute(
        """SELECT 1 FROM tasks t WHERE t.project_id=? AND t.id<>? AND
        (t.state NOT IN ('draft','completed') OR EXISTS
         (SELECT 1 FROM role_assignments r WHERE r.task_id=t.id AND r.released_at IS NULL))""",
        (spec.project, spec.task),
    ).fetchone()
    require(not conflict, "worktree_in_use")
    if task["state"] != "implementing":
        require(
            not w.db.execute(
                """SELECT 1 FROM role_assignments WHERE task_id=?
                   AND role='coder' AND released_at IS NULL""",
                (spec.task,),
            ).fetchone(),
            "writer_reserved",
        )
    if in_progress:
        return task
    require(
        not w.db.execute(
            """SELECT 1 FROM audit_events a WHERE a.project_id=?
        AND a.event='git_attempt' AND NOT EXISTS (
            SELECT 1 FROM audit_events b WHERE b.task_id=a.task_id AND b.event='git_committed'
            AND json_extract(b.details,'$.approval')=json_extract(a.details,'$.approval'))""",
            (spec.project,),
        ).fetchone(),
        "unresolved_commit_attempt",
    )
    return task


def _layout(spec, lock):
    root = local_path(spec.worktree)
    repo = local_path(spec.repo)
    require((root / ".git").is_file() and repo != root, "linked_checkout_required")
    admin, common, identity = git.layout(root, owned_lock=lock)
    require(common == local_path(repo / ".git"), "wrong_repository")
    require(re.fullmatch(r"feature/[a-z0-9][a-z0-9_-]{0,79}", spec.branch), "invalid_feature")
    ref = "refs/heads/" + spec.branch
    expected = "ref: " + ref
    require(local_path(admin / "HEAD").read_text("utf8").strip() == expected, "wrong_branch")
    require(not (admin / "locked").exists(), "worktree_locked")
    # Check every linked checkout including the main worktree for a shared branch.
    for other in [common, *local_path(common / "worktrees").iterdir()]:
        if other != admin:
            head = local_path(other / "HEAD").read_text("utf8").strip()
            require(head.casefold() != expected.casefold(), "branch_in_use")
    for file in (
        common / "logs" / ref,
        admin / "logs/HEAD",
        common / ref,
        admin / "index",
        common / "config",
    ):
        path = local_path(file)
        if path.exists():
            require(path.is_file() and path.stat().st_nlink == 1)
    for folder in (common, admin):
        hooks = local_path(folder / "hooks")
        if hooks.exists():
            require(
                all(p.name.endswith(".sample") for p in hooks.iterdir()), "hooks_unsupported"
            )
    return root, admin, common, identity


def _run(spec, admin, *args, data=None, scratch=None, check_policy=False):
    root = local_path(spec.worktree)
    exe = git.executable(root)
    require(not Path(exe).is_relative_to(local_path(spec.repo)))
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_NO_LAZY_FETCH="1",
        GIT_OPTIONAL_LOCKS="0",
        GIT_ALLOW_PROTOCOL="",
        GIT_TERMINAL_PROMPT="0",
    )
    if check_policy:
        # Inspect policy keys only. Never follow includes or silently skip signing/hooks.
        require(
            not any(
                k in os.environ
                for k in (
                    "GIT_CONFIG_GLOBAL",
                    "GIT_CONFIG_SYSTEM",
                    "GIT_CONFIG_COUNT",
                    "GIT_CONFIG_PARAMETERS",
                )
            ),
            "policy_unverified",
        )
        env.pop("GIT_CONFIG_NOSYSTEM")
        env.pop("GIT_CONFIG_GLOBAL")
        for key in ("HOME", "USERPROFILE", "XDG_CONFIG_HOME", "PROGRAMDATA"):
            if os.environ.get(key):
                folder = Path(os.environ[key])
                require(folder.is_absolute())
                env[key] = str(local_path(folder))
        require("HOME" in env or "USERPROFILE" in env, "policy_unverified")
    if scratch:
        env["GIT_INDEX_FILE"] = str(scratch)
    result = subprocess.run(
        [exe, "--git-dir=" + str(admin), "--work-tree=" + str(root), *args],
        input=data if data is not None else b"",
        cwd=admin,
        env=env,
        capture_output=True,
        timeout=15,
    )
    require(result.returncode == 0 and not result.stderr, "local_git_error")
    return result.stdout


def _policy(spec, admin, common):
    effective = (
        _run(
            spec,
            admin,
            "config",
            "--no-includes",
            "--name-only",
            "--list",
            "-z",
            check_policy=True,
        )
        .lower()
        .split(b"\0")
    )
    require(
        not any(
            k
            in (
                b"core.hookspath",
                b"commit.gpgsign",
                b"commit.template",
                b"core.fsmonitor",
                b"core.worktree",
            )
            or k.startswith((b"include.", b"includeif."))
            for k in effective
        ),
        "unsupported_git_policy",
    )
    # Read names only. Unsupported local execution, signing and redirection policies block.
    raw = _run(
        spec,
        admin,
        "config",
        "--file",
        str(common / "config"),
        "--no-includes",
        "--name-only",
        "--list",
        "-z",
    )
    keys = raw.lower().split(b"\0")
    require(
        keys.count(b"user.name") == 1 and keys.count(b"user.email") == 1,
        "local_author_required",
    )
    allowed = {
        b"",
        b"user.name",
        b"user.email",
        b"core.repositoryformatversion",
        b"core.filemode",
        b"core.bare",
        b"core.logallrefupdates",
        b"core.symlinks",
        b"core.ignorecase",
        b"core.autocrlf",
        b"core.precomposeunicode",
        b"core.protectntfs",
    }
    require(
        all(
            k in allowed
            or re.fullmatch(rb"(remote\..+\.(url|fetch)|branch\..+\.(remote|merge))", k)
            for k in keys
        ),
        "unsupported_git_policy",
    )
    return hashlib.sha256((common / "config").read_bytes()).hexdigest()


def _inspect(spec, task, lock=None):
    require(
        0 < len(spec.message) <= 200
        and spec.message.isprintable()
        and spec.message.strip() == spec.message,
        "invalid_message",
    )
    require(
        spec.files
        and all(
            p.isprintable()
            and "\\" not in p
            and not any(
                part.lower() in (".git", ".env", "credentials", "id_rsa", "id_ed25519")
                or part.lower().endswith((".pem", ".key", ".pfx", ".db", ".log"))
                or part.lower().startswith(".env.")
                for part in p.split("/")
            )
            for p in spec.files
        ),
        "unsafe_file_scope",
    )
    root, admin, common, identity = _layout(spec, lock)
    policy = _policy(spec, admin, common)
    index = (admin / "index").read_bytes()
    require(
        index[:4] == b"DIRC"
        and len(index) >= 32
        and hashlib.sha1(index[:-20], usedforsecurity=False).digest() == index[-20:],
        "invalid_index",
    )
    snapshot = git.sample(root, identity, owned_lock=lock, paths=spec.files)
    require(snapshot["staged"][0] > 0, "nothing_staged")
    require(index == (admin / "index").read_bytes(), "index_changed")
    artifact = "local-git-v1:" + git.digest(
        [
            spec.project,
            spec.task,
            task["revision"],
            task["scope"],
            spec.branch,
            sorted(spec.files),
            spec.message,
            snapshot,
            policy,
            hashlib.sha256(index).hexdigest(),
        ]
    )
    return artifact, snapshot, admin, index


def plan(spec: Scope):
    require(not restricted(), "profile_offline")
    with read_registry(database_path()) as db:
        task = _task(Workflow(db), spec)
        require(
            task["state"] in ("implementing", "waiting_review", "verified", "pending", "ready"),
            "invalid_task_state",
        )
        artifact, snapshot, _, _ = _inspect(spec, task)
        require(artifact == _inspect(spec, task)[0], "observation_race")
        if task["state"] != "implementing":
            require(task["artifact"] == artifact, "artifact_changed")
        return {
            "artifact": artifact,
            "branch": spec.branch,
            "head": snapshot["head"],
            "staged": len(spec.files),
            "read_only": True,
            "execution_authorized": False,
        }


@contextmanager
def _index_lock(admin):
    path = local_path(admin / "index.lock")
    with path.open("xb") as handle:
        stamp = git.identity(path)
        try:
            yield stamp
        finally:
            handle.close()
            if git.identity(path) == stamp:
                path.unlink()


def _oid(output):
    require(re.fullmatch(rb"[0-9a-f]{40}", output.strip()), "invalid_object")
    return output.strip().decode("ascii")


def _publish(spec, task, expected, lock, snapshot, admin, index):
    # Freeze the exact validated index. write-tree never opens the live index for writing.
    with tempfile.TemporaryDirectory(dir=database_path().parent) as tmp:
        copy = Path(tmp) / "index"
        copy.write_bytes(index)
        tree = _oid(_run(spec, admin, "write-tree", scratch=copy))
    rows = _run(spec, admin, "ls-tree", "-rz", tree).split(b"\0")[:-1]
    require(git.digest(git.entries(rows, False)) == snapshot["tree_digest"], "unexpected_tree")
    parent = snapshot["head"]
    oid = _oid(
        _run(
            spec, admin, "commit-tree", tree, "-p", parent, data=(spec.message + "\n").encode()
        )
    )
    require(_inspect(spec, task, lock)[0] == expected, "changed_before_publish")
    _run(spec, admin, "update-ref", "--no-deref", "refs/heads/" + spec.branch, oid, parent)
    require(
        git.head_at(admin, admin.parent.parent) == (snapshot["branch"], oid), "ref_unconfirmed"
    )
    return oid


def commit(spec: Scope, approval: str, fingerprint: str):
    require(not restricted(), "profile_offline")
    path = database_path()
    with registry(path) as db:
        w = Workflow(db)
        task = _task(w, spec)
        grant = w.approval(approval)
        require(
            grant["task_id"] == spec.task
            and grant["action"] == "commit"
            and grant["fingerprint"] == fingerprint,
            "wrong_approval",
        )
        w.check(grant, "approved", "ready")
        expected, _, admin, _ = _inspect(spec, task)
        require(task["artifact"] == grant["target"] == expected, "approved_plan_changed")
        # Persist intent first. A crash between Git and SQLite must never cause an auto-retry.
        w.event(
            spec.project, "git_attempt", task=spec.task, approval=approval, artifact=expected
        )
    try:
        with registry(path) as db, _index_lock(admin) as lock:
            w = Workflow(db)
            current = w.approval(approval)
            _task(w, spec, in_progress=True)
            require(current == grant, "approval_changed")
            task = w.check(current, "approved", "ready")
            actual, snapshot, actual_admin, index = _inspect(spec, task, lock)
            require(actual == expected and actual_admin == admin, "changed_before_commit")
            oid = _publish(spec, task, expected, lock, snapshot, admin, index)
            w.record(approval, local_commit=oid)
        return {
            "commit": oid,
            "parent": snapshot["head"],
            "state": "committed",
            "approval": approval,
        }
    except Exception:
        raise git.Unavailable("unresolved_commit_attempt_check_ref_and_audit") from None
