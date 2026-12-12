import json
import os
import socket
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agentpilot.cli import app
from agentpilot.projects import register
from agentpilot.storage import database_path, registry

runner = CliRunner()


@pytest.fixture(autouse=True)
def environment(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "한글 경로"))
    monkeypatch.chdir(tmp_path)

    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected network access")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


def invoke(*args, fail=False):
    result = runner.invoke(app, ["project", *map(str, args), "--json"])
    if fail:
        assert result.exit_code == 2, result.output
        return result.stderr
    assert result.exit_code == 0, (result.output, result.exception)
    return json.loads(result.stdout)


def snapshot(root):
    return {
        p.relative_to(root): p.read_bytes() if p.is_file() else None for p in root.rglob("*")
    }


@pytest.mark.parametrize("git", [True, False])
def test_preserve_project(tmp_path, git, monkeypatch):
    root = tmp_path / "개발 프로젝트"
    root.mkdir()
    if git:
        subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
        subprocess.run(
            ["git", "-C", str(root), "remote", "add", "origin", "https://example.invalid/a"],
            check=True,
        )
    for file in ("AGENTS.md", "CLAUDE.md", "source.py"):
        (root / file).write_bytes(b"unchanged")
    before = snapshot(root)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("Unexpected process"))
    item = invoke("add", root)
    assert item["git_marker"] is git
    assert item["name"] == root.name
    assert item["priority"] == 50
    assert item["active"]
    assert invoke("show", item["id"]) == item
    assert invoke("list") == [item]
    assert "already registered" in invoke("add", root.name, fail=True)
    if os.name == "nt":
        assert "already registered" in invoke("add", str(root).upper(), fail=True)
    assert not invoke("deactivate", item["id"])["active"]
    assert invoke("list") == []
    assert len(invoke("list", "--all")) == 1
    assert "already registered" in invoke("add", root, fail=True)
    assert invoke("activate", item["id"]) == item
    assert snapshot(root) == before


def test_settings_and_order(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    file = Path(__file__).resolve().parents[1] / "examples/project.toml"
    one = invoke("add", a, "--priority", 0, "--settings", file)
    assert one["settings"]["roles"]["coder"] == "mock-a"
    two = invoke("add", b, "--name", "두 번째")
    assert invoke("list") == [two, one]
    config = tmp_path / "policy.toml"
    config.write_text('workflow="offline"')
    new = invoke("update", one["id"], "--priority", 100, "--name", "A", "--settings", config)
    assert new["settings"] == {"workflow": "offline"}
    assert new["name"] == "A"
    assert invoke("list") == [new, two]
    for invalid in ("roles=1", "test=0", "unknown=true", "bad =", 'workflow=""'):
        config.write_text(invalid)
        invoke("update", one["id"], "--settings", config, fail=True)
    invoke("update", one["id"], "--priority", 101, fail=True)
    invoke("update", one["id"], "--name", "  ", fail=True)
    assert invoke("show", one["id"]) == new


def test_invalid_paths_and_ids(tmp_path):
    invoke("add", "missing", fail=True)
    invoke("add", tmp_path, fail=True)
    assert not database_path().exists()
    invoke("show", "unknown", fail=True)
    invoke("add", database_path().parent, fail=True)
    invoke("add", database_path(), fail=True)
    assert invoke("list") == []


def test_git_boundary(tmp_path):
    root = tmp_path / "checkout"
    child = root / "child"
    child.mkdir(parents=True)
    (root / ".git").write_text("gitdir: ../metadata")
    invoke("add", child, fail=True)
    item = invoke("add", root)
    assert item["git_marker"]
    root.rename(tmp_path / "moved")
    assert invoke("show", item["id"]) == item


def test_storage_under_git_rejected(tmp_path):
    (tmp_path / ".git").mkdir()
    assert "outside Git" in invoke("list", fail=True)
    assert not (tmp_path / "한글 경로").exists()


def test_schema_and_rollback():
    db = database_path()
    with pytest.raises(RuntimeError), registry(db) as conn:
        conn.execute("CREATE TABLE incomplete(test TEXT)")
        raise RuntimeError
    with registry(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        assert not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='incomplete'"
        ).fetchone()
        conn.execute("PRAGMA user_version=99")
    assert "newer" in invoke("list", fail=True)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 99


def test_foreign_database():
    db = database_path()
    db.parent.mkdir(parents=True)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE unrelated (n INTEGER)")
    assert "Unrecognized" in invoke("list", fail=True)


def test_concurrent_registration(tmp_path):
    target = tmp_path / "shared"
    target.mkdir()

    def attempt(_):
        try:
            return register(target, None, 50, {})
        except ValueError as exc:
            assert "already registered" in str(exc)
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(attempt, range(4)))
    saved = [item for item in results if item]
    assert len(saved) == 1
    assert invoke("list") == saved


def test_database_hardlink_rejected(tmp_path):
    db = database_path()
    db.parent.mkdir(parents=True)
    original = tmp_path / "other"
    original.write_bytes(b"untouched")
    db.hardlink_to(original)
    assert "Unsafe" in invoke("list", fail=True)
    assert original.read_bytes() == b"untouched"
