import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from agentpilot import assignments, checkpoints, git_snapshot, pool, projects, recovery
from agentpilot.mock import MockAdapter
from agentpilot.storage import database_path, read_registry, registry
from agentpilot.workflow import Workflow


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    root = tmp_path / "테스트 checkout"
    root.mkdir()
    exe = shutil.which("git")
    assert exe
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "PATH") if k in os.environ}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        HOME=str(tmp_path),
        GIT_ALLOW_PROTOCOL="",
        GIT_TERMINAL_PROMPT="0",
    )

    def git(*args):
        subprocess.run(
            [
                exe,
                "-c",
                "user.name=fixture",
                "-c",
                "user.email=test@example.invalid",
                "-c",
                "core.autocrlf=false",
                *args,
            ],
            cwd=root,
            check=True,
            env=env,
            capture_output=True,
            timeout=20,
        )

    git("init", "--template=", "-b", "main")
    (root / "tracked").write_bytes(b"base")
    git("add", "tracked")
    git("commit", "-m", "fixture")
    return root, git


def register(root):
    project = projects.register(root, None, 50, {})["id"]
    with registry(database_path()) as db:
        task = Workflow(db).create(project, "goal", "scope")["id"]
    return project, task


def save(key, root):
    return checkpoints.save(*key, "done", "next", root)["id"]


def compare(key, cp, root):
    before = database_path().read_bytes()
    report = checkpoints.compare_git(*key, cp, root)
    assert before == database_path().read_bytes()
    assert report["read_only"] and not report["execution_authorized"]
    assert report["decision"] == "user_confirmation_required"
    return report


def test_dirty(repo):
    root, git = repo
    key = register(root)
    cp = save(key, root)
    assert compare(key, cp, root)["comparison"] == "observed_match"
    file = root / "tracked"
    file.write_bytes(b"edit")
    git("add", "tracked")
    file.write_bytes(b"more")
    extra = root / "private-name"
    extra.write_bytes(b"private-data")
    assert set(compare(key, cp, root)["changed"]) == {"staged", "unstaged", "untracked"}
    cp = save(key, root)
    before = file.stat()
    file.write_bytes(b"same")
    os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
    extra.write_bytes(b"private-edit")
    report = compare(key, cp, root)
    assert set(report["changed"]) == {"unstaged", "untracked"}
    assert report["baseline"] == report["current"]
    git("add", "tracked")
    assert "staged" in compare(key, cp, root)["changed"]
    for raw in (database_path().read_bytes(), json.dumps(report).encode()):
        assert b"private-name" not in raw and b"private-data" not in raw


def test_branch_and_head(repo):
    root, git = repo
    key = register(root)
    cp = save(key, root)
    git("switch", "-c", "other")
    assert compare(key, cp, root)["changed"] == ["branch"]
    git("commit", "--allow-empty", "-m", "new")
    assert set(compare(key, cp, root)["changed"]) == {"head", "branch"}
    git("switch", "--detach")
    assert compare(key, cp, root)["current"]["branch_id"] is None


def test_bound_linked_worktree(repo, tmp_path):
    root, git = repo
    link = tmp_path / "linked"
    git("worktree", "add", "--detach", str(link))
    key = register(link)
    cp = save(key, link)
    assert compare(key, cp, link)["comparison"] == "observed_match"
    assert compare(key, cp, root)["reason"] == "wrong_worktree"
    with pytest.raises(ValueError):
        save(key, root)
    assert len(checkpoints.history(*key)) == 1
    with pytest.raises(ValueError):
        compare(register(root), cp, root)


def test_swapped_checkout(repo, tmp_path):
    root, _ = repo
    key = register(root)
    cp = save(key, root)
    root.rename(tmp_path / "original")
    shutil.copytree(tmp_path / "original", root)
    assert compare(key, cp, root)["reason"] == "worktree_identity_changed"


def test_readonly_and_isolation(repo, monkeypatch):
    root, git = repo
    (root / ".gitattributes").write_text("tracked filter=probe diff=probe\n")
    (root / ".gitignore").write_text("ignored\n")
    (root / "ignored").write_text("hidden")
    (root / "tracked").write_text("edited")
    for option in ("core.fsmonitor", "filter.probe.clean", "diff.probe.command"):
        git("config", option, "echo invoked > ran")
    git("config", "filter.probe.required", "true")
    git("config", "remote.origin.url", "https://private.invalid/local")
    monkeypatch.setenv("GIT_DIR", str(root / "missing"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(root / "wrong"))
    key = register(root)

    def files():
        return {
            p: (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()
        }

    before = files()
    cp = save(key, root)
    report = compare(key, cp, root)
    assert report["current"]["untracked"] == 2
    assert report["current"]["unstaged"] == 1
    assert files() == before
    assert "private.invalid" not in str(report)
    assert b"private.invalid" not in database_path().read_bytes()


def test_fail_closed(repo, monkeypatch):
    root, _ = repo
    key = register(root)
    cp = save(key, root)
    lock = root / ".git/index.lock"
    lock.touch()
    assert compare(key, cp, root)["reason"] == "git_busy"
    lock.unlink()
    with monkeypatch.context() as m:
        m.setattr(shutil, "which", lambda _: None)
        assert compare(key, cp, root)["reason"] == "git_missing"
    with monkeypatch.context() as m:

        def fail(*args, **kwargs):
            raise subprocess.TimeoutExpired("sensitive", 10)

        m.setattr(subprocess, "run", fail)
        assert compare(key, cp, root)["reason"] == "git_error"
    original = git_snapshot.sample

    def race(*args):
        result = original(*args)
        (root / "tracked").write_bytes(b"race")
        return result

    monkeypatch.setattr(git_snapshot, "sample", race)
    assert compare(key, cp, root)["reason"] == "observation_race"


def test_old_checkpoint(repo):
    root, _ = repo
    key = register(root)
    old = checkpoints.save(*key, "done", "next")["id"]
    with registry(database_path()) as db:
        db.execute("DROP TABLE git_baselines")
        db.execute("PRAGMA user_version=6")
    before = database_path().read_bytes()
    with pytest.raises(ValueError):
        checkpoints.compare_git(*key, old, root)
    assert before == database_path().read_bytes()
    with registry(database_path()) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 7
    assert checkpoints.restore(*key, old)["saved"]["notes"]["completed"] == "done"
    assert compare(key, old, root)["reason"] == "missing_baseline"
    cp = save(key, root)
    assert compare(key, old, root)["reason"] == "stale_checkpoint"
    with registry(database_path()) as db:
        Workflow(db).revise(key[1], "new")
    assert compare(key, cp, root)["reason"] == "stale_checkpoint"


def test_approval_and_assignment_are_separate(repo):
    root, _ = repo
    key = register(root)
    pool.register("dev", pool.Provider.CLAUDE, [pool.Role.CODER], "mock-a")
    with registry(database_path()) as db:
        workflow = Workflow(db)
        approval = workflow.request(key[1], "implementation", "dev")["id"]
        workflow.resolve(approval, approve=True, reason="fixture")
    held = assignments.assign(key[1], pool.Role.CODER, "dev", MockAdapter())
    with registry(database_path()) as db:
        Workflow(db).record(approval)
    cp = save(key, root)
    before = recovery.inspect_task(*key)
    result = compare(key, cp, root)
    assert result["comparison"] == "observed_match"
    assert result["approval_status"] == "consumed"
    assert before == recovery.inspect_task(*key)
    assert before["decision"] == "user_confirmation_required"
    with read_registry(database_path()) as db:
        assert (
            db.execute("SELECT id FROM role_assignments WHERE released_at IS NULL").fetchone()[
                0
            ]
            == held["id"]
        )
    with registry(database_path()) as db:
        db.execute("UPDATE approvals SET status='invalidated'")
    assert compare(key, cp, root)["reason"] == "stale_checkpoint"


def test_unverified_scope(repo):
    root, git = repo
    key = register(root)
    cp = save(key, root)
    git("config", "core.worktree", "../other")
    assert compare(key, cp, root)["comparison"] == "unknown"


def test_invalid_baseline_rejected_before_git_or_display(repo, monkeypatch):
    root, _ = repo
    key = register(root)
    cp = save(key, root)
    monkeypatch.setattr(git_snapshot, "observe", lambda *args: pytest.fail("unexpected Git"))
    with registry(database_path()) as db:
        original = db.execute("SELECT snapshot FROM git_baselines").fetchone()[0]
    for field, value in (
        ("head", "private-note"),
        ("branch", {}),
        ("staged", [False, "0" * 64]),
        ("untracked", [1, "invalid"]),
        ("scope", None),
    ):
        with registry(database_path()) as db:
            data = {**json.loads(original), field: value}
            db.execute("UPDATE git_baselines SET snapshot=?", (json.dumps(data),))
        report = compare(key, cp, root)
        assert report["reason"] == "invalid_baseline"
        assert "private-note" not in str(report)


def test_no_temp_probe_inside_checkout(repo, monkeypatch):
    root, _ = repo
    key = register(root)
    cp = save(key, root)
    monkeypatch.setenv("TMPDIR", str(root))
    monkeypatch.setattr(git_snapshot.tempfile, "gettempdir", lambda: pytest.fail("temp probe"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected Git"))
    assert compare(key, cp, root)["comparison"] == "unknown"


def test_git_cli(repo, tmp_path):
    root, _ = repo
    key = register(root)
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "LOCALAPPDATA") if k in os.environ}
    env.update(
        TEMP=str(tmp_path), TMP=str(tmp_path), PATH=str(Path(shutil.which("git")).parent)
    )
    if os.environ.get("AGENTPILOT_TEST_EXE") == "1":
        exe = tmp_path / "AgentPilot.exe"
        shutil.copyfile(Path(__file__).resolve().parents[1] / "dist" / exe.name, exe)
        entry = [exe]
    elif os.name == "nt":
        entry = [Path(sys.executable).with_name("agentpilot.exe")]
    else:
        entry = [sys.executable, "-IB", "-m", "agentpilot"]

    def cli(action, *args):
        result = subprocess.run(
            [*entry, "checkpoint", action, *key, *args, "--worktree", root],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            check=True,
            timeout=60,
        )
        return json.loads(result.stdout)

    cp = cli("save", "--completed", "done", "--next", "next")["id"]
    before = database_path().read_bytes()
    assert cli("compare-git", cp)["comparison"] == "observed_match"
    (root / "tracked").write_bytes(b"edit")
    assert cli("compare-git", cp)["changed"] == ["unstaged"]
    assert before == database_path().read_bytes()
