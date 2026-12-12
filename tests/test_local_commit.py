"""Only disposable repos, test authors and synthetic workflow approvals."""

import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from agentpilot import git_snapshot, local_commit, projects
from agentpilot.storage import database_path, read_registry, registry
from agentpilot.workflow import Workflow


@pytest.fixture
def feature(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    link = tmp_path / "기능 checkout"
    root.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "db"))
    exe = shutil.which("git")
    assert exe
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_ALLOW_PROTOCOL="",
        PATH=str(Path(exe).parent),
        LOCALAPPDATA=os.environ["LOCALAPPDATA"],
        TMP=str(tmp_path),
        TEMP=str(tmp_path),
        HOME=str(tmp_path),
        PYTHONUTF8="1",
    )

    def git(*args, main=False):
        return subprocess.check_output(
            [exe, *args],
            cwd=root if main or not link.exists() else link,
            env=env,
            stderr=subprocess.PIPE,
            timeout=20,
        ).strip()

    git("init", "--template=", "-b", "main")
    git("config", "user.name", "fixture")
    git("config", "user.email", "test@example.invalid")
    git("config", "core.autocrlf", "false")
    (root / "file.txt").write_bytes(b"base")
    git("add", "file.txt")
    git("commit", "-m", "fixture")
    branch = "feature/demo"
    git("worktree", "add", "-b", branch, str(link))
    (link / "file.txt").write_bytes(b"private-synthetic-edit")
    git("add", "file.txt")
    project = projects.register(link, None, 50, {"git_policy": "write"})["id"]
    with registry(database_path()) as db:
        w = Workflow(db)
        task = w.create(project, "fixture", "feature only")["id"]
        approval = w.request(task, "implementation", "dev")["id"]
        w.resolve(approval, approve=True, reason="fixture")
        w.record(approval)
    spec = local_commit.Scope(project, task, root, link, branch, ("file.txt",), "기능 수정")
    return spec, git, env


def approve(spec):
    target = local_commit.plan(spec)["artifact"]
    with registry(database_path()) as db:
        w = Workflow(db)
        w.submit(spec.task, target)
        w.review(spec.task, "reviewer", target, passed=True, reason="synthetic")
        grant = w.request(spec.task, "commit", target)
        w.resolve(grant["id"], approve=True, reason="fixture")
    return grant["id"], grant["fingerprint"]


def test_local_commit_cli(feature, tmp_path):
    spec, git, env = feature
    if os.environ.get("AGENTPILOT_TEST_EXE") == "1":
        exe = tmp_path / "AgentPilot.exe"
        shutil.copyfile(Path(__file__).resolve().parents[1] / "dist" / exe.name, exe)
        entry = [exe]
    elif os.name == "nt":
        entry = [Path(sys.executable).with_name("agentpilot.exe")]
    else:
        entry = [sys.executable, "-IB", "-m", "agentpilot"]

    def call(*args, deny=False):
        result = subprocess.run(
            [*entry, *args], env=env, cwd=tmp_path, capture_output=True, timeout=60
        )
        assert result.returncode == (2 if deny else 0), result.stderr
        assert b"private-synthetic" not in result.stdout + result.stderr
        if not deny:
            return json.loads(result.stdout)

    args = spec.project, spec.task, spec.repo, spec.worktree, spec.branch, spec.message
    admin = git_snapshot.layout(spec.worktree)[0]
    index = (admin / "index").read_bytes()
    before = database_path().read_bytes()
    parent = git("rev-parse", "HEAD").decode()
    target = call("git", "plan", *args, "--file", "file.txt")["artifact"]
    assert before == database_path().read_bytes()
    call("task", "submit", spec.task, target)
    call("task", "review", spec.task, "reviewer", target, "pass", "fixture")
    request = call("task", "request", spec.task, "commit", target)
    key = request["id"], request["fingerprint"]
    command = "git", "commit", *args, *key, "--file", "file.txt"
    call(*command, deny=True)
    call("task", "approve", *key, "fixture")
    call("task", "record", key[0], deny=True)
    result = call(*command)
    assert result["parent"] == parent == git("rev-parse", "HEAD", main=True).decode()
    assert git("rev-parse", "HEAD^").decode() == parent
    assert git("show", "HEAD:file.txt") == b"private-synthetic-edit"
    assert git("log", "-1", "--format=%s").decode() == spec.message
    call(*command, deny=True)
    assert git("rev-parse", "HEAD").decode() == result["commit"]
    assert (admin / "index").read_bytes() == index
    assert not (admin / "index.lock").exists()
    assert b"private-synthetic" not in database_path().read_bytes()
    with read_registry(database_path()) as db:
        assert Workflow(db).approval(key[0])["status"] == "consumed"
        assert Workflow(db).task(spec.task)["state"] == "committed"


@pytest.mark.parametrize(
    "change", ["file", "staged", "head", "extra", "message", "branch", "lock", "policy"]
)
def test_approval_drift(feature, change):
    spec, git, _ = feature
    key = approve(spec)
    root = spec.worktree
    admin = git_snapshot.layout(root)[0]
    if change in ("file", "staged"):
        (root / "file.txt").write_bytes(b"different")
        if change == "staged":
            git("add", "file.txt")
    elif change == "head":
        git("commit", "--only", "--allow-empty", "-m", "concurrent fixture")
    elif change == "extra":
        (root / "extra").write_bytes(b"outside")
    elif change == "message":
        spec = replace(spec, message="different")
    elif change == "branch":
        git("switch", "-c", "feature/other")
    elif change == "lock":
        (admin / "index.lock").touch()
    elif change == "policy":
        git("config", "commit.gpgSign", "true")
    before = (
        database_path().read_bytes(),
        git("rev-parse", "HEAD"),
        (admin / "index").read_bytes(),
    )
    with pytest.raises(git_snapshot.Unavailable):
        local_commit.commit(spec, *key)
    assert before == (
        database_path().read_bytes(),
        git("rev-parse", "HEAD"),
        (admin / "index").read_bytes(),
    )
    assert (admin / "index.lock").exists() == (change == "lock")


def test_scope_and_auth(feature, tmp_path):
    spec, git, _ = feature
    for invalid in (
        replace(spec, repo=tmp_path),
        replace(spec, worktree=spec.repo),
        replace(spec, branch="main"),
        replace(spec, files=(".env",)),
        replace(spec, files=("unrelated",)),
        replace(spec, files=()),
    ):
        with pytest.raises(git_snapshot.Unavailable):
            local_commit.plan(invalid)
    (spec.worktree / "extra").write_bytes(b"extra")
    git("add", "extra")
    with pytest.raises(git_snapshot.Unavailable, match="scope_mismatch"):
        local_commit.plan(spec)
    spec = replace(spec, files=("file.txt", "extra"))
    key = approve(spec)
    with pytest.raises(git_snapshot.Unavailable, match="wrong_approval"):
        local_commit.commit(spec, key[0], "0" * 64)
    with registry(database_path()) as db:
        Workflow(db).revise(spec.task, "different scope")
    with pytest.raises(ValueError):
        local_commit.commit(spec, *key)


def test_worktree_exclusivity(feature):
    spec, _, _ = feature
    key = approve(spec)
    with registry(database_path()) as db:
        w = Workflow(db)
        other = w.create(spec.project, "other", "other")["id"]
        w.request(other, "implementation", "someone")
    with pytest.raises(git_snapshot.Unavailable, match="worktree_in_use"):
        local_commit.commit(spec, *key)


def test_hook_and_signing_policy(feature, tmp_path):
    spec, _, _ = feature
    hooks = spec.repo / ".git/hooks"
    hooks.mkdir(exist_ok=True)
    marker = hooks / "pre-commit"
    marker.write_text("exit 1")
    with pytest.raises(git_snapshot.Unavailable, match="hooks_unsupported"):
        local_commit.plan(spec)
    marker.unlink()
    (tmp_path / ".gitconfig").write_text("[commit]\n gpgsign = true\n")
    with pytest.raises(git_snapshot.Unavailable, match="unsupported_git_policy"):
        local_commit.plan(spec)


def test_race_after_object_creation(feature, monkeypatch):
    spec, git, _ = feature
    key = approve(spec)
    parent = git("rev-parse", "HEAD")
    run = local_commit._run

    def race(spec, admin, *args, **kwargs):
        value = run(spec, admin, *args, **kwargs)
        if args[0] == "commit-tree":
            (spec.worktree / "file.txt").write_bytes(b"later")
        return value

    monkeypatch.setattr(local_commit, "_run", race)
    with pytest.raises(git_snapshot.Unavailable, match="unresolved_commit_attempt"):
        local_commit.commit(spec, *key)
    assert git("rev-parse", "HEAD") == parent
    with pytest.raises(git_snapshot.Unavailable, match="unresolved_commit_attempt"):
        local_commit.commit(spec, *key)
    with read_registry(database_path()) as db:
        assert Workflow(db).task(spec.task)["state"] == "ready"


def test_unconfirmed_ref_update_is_not_retried(feature, monkeypatch):
    spec, git, _ = feature
    key = approve(spec)
    previous = git("rev-parse", "HEAD")
    run = local_commit._run

    def interrupted(spec, admin, *args, **kwargs):
        data = run(spec, admin, *args, **kwargs)
        if args[0] == "update-ref":
            raise TimeoutError
        return data

    monkeypatch.setattr(local_commit, "_run", interrupted)
    for _ in range(2):
        with pytest.raises(git_snapshot.Unavailable, match="unresolved_commit_attempt"):
            local_commit.commit(spec, *key)
    assert git("rev-parse", "HEAD^") == previous
    with read_registry(database_path()) as db:
        assert Workflow(db).task(spec.task)["state"] == "ready"
        assert (
            db.execute(
                "SELECT count(*) FROM audit_events WHERE event='git_attempt'"
            ).fetchone()[0]
            == 1
        )


def test_competing_commits(feature):
    spec, git, _ = feature
    key = approve(spec)
    previous = git("rev-parse", "HEAD")

    def attempt(_):
        try:
            return local_commit.commit(spec, *key)["state"]
        except (ValueError, git_snapshot.Unavailable):
            return "blocked"

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(attempt, range(2))) == ["blocked", "committed"]
    assert git("rev-parse", "HEAD^") == previous
