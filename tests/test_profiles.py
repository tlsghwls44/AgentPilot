"""All profiles, SQLite files, policies and adapters here are synthetic."""

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agentpilot import git_snapshot, herdr, profiles, projects
from agentpilot.cli import app
from agentpilot.storage import (
    APP_ID,
    COMPANY_APP_ID,
    database_path,
    read_registry,
    registry,
)

COMPANY = ("--profile", "company")
PERSONAL = ("--profile", "personal")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENTPILOT_PROFILE", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Real service or process access")

    monkeypatch.setattr(socket, "getaddrinfo", unexpected)
    monkeypatch.setattr(socket.socket, "connect", unexpected)
    monkeypatch.setattr(subprocess, "Popen", unexpected)
    monkeypatch.setattr(herdr, "executable", unexpected)
    monkeypatch.setattr(git_snapshot, "executable", unexpected)


def cli(*args, denied=False):
    result = CliRunner().invoke(app, [str(arg) for arg in args])
    assert result.exit_code == (2 if denied else 0), (result.output, result.exception)
    if not denied:
        return json.loads(result.stdout)


def path_for(profile):
    with profiles.select(profile):
        return database_path()


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "work",
        "compnay",
        "COMPANY",
        " company",
        "../personal",
        r"..\personal",
        r"C:\fake",
        r"\\server\share",
        "personal/company",
    ],
)
def test_invalid_profile_never_falls_back(tmp_path, offline, bad):
    cli("--profile", bad, "project", "list", "--json", denied=True)
    assert not (tmp_path / "local").exists()


def test_no_implicit_switch(tmp_path, monkeypatch, offline):
    cli(*COMPANY, *PERSONAL, "project", "list", "--json", denied=True)
    cli(*COMPANY, *COMPANY, "project", "list", "--json", denied=True)
    assert cli(*COMPANY, "status", "--json")["profile"] == "company"
    assert cli("status", "--json")["profile"] == "personal"
    monkeypatch.setenv("AGENTPILOT_PROFILE", "company")
    assert cli("status", "--json")["company_restrictions"]
    cli(*PERSONAL, "project", "list", "--json", denied=True)
    monkeypatch.setenv("AGENTPILOT_PROFILE", "invalid")
    cli("project", "list", "--json", denied=True)
    assert not (tmp_path / "local").exists()


def test_project_task_isolation_and_local_workflow(tmp_path, offline):
    personal = path_for("personal")
    company = path_for("company")
    assert personal == tmp_path / "local/AgentPilot/data/agentpilot.db"
    assert company == tmp_path / "local/AgentPilot/profiles/company/data/agentpilot.db"
    ids = []
    for profile, folder in ((PERSONAL, "one"), (COMPANY, "two")):
        root = tmp_path / folder
        root.mkdir()
        key = cli(*profile, "project", "add", root, "--name", "same", "--json")["id"]
        task = cli(*profile, "task", "create", key, folder, "scope")["id"]
        cp = cli(
            *profile, "checkpoint", "save", key, task, "--completed", "done", "--next", "next"
        )["id"]
        ids.append((key, task, cp))
        assert not list(root.iterdir())
    assert not company.samefile(personal)
    before = personal.read_bytes()
    foreign, local = ids
    for profile, own, other in ((COMPANY, local, foreign), (PERSONAL, foreign, local)):
        assert [p["id"] for p in cli(*profile, "project", "list", "--json")] == [own[0]]
        cli(*profile, "task", "show", other[1], denied=True)
        cli(*profile, "checkpoint", "show", *other, denied=True)
        cli(*profile, "checkpoint", "show", *own[:2], other[2], denied=True)
        report = cli(*profile, "dashboard", "--json")
        assert report["profile"] == profile[1] and other[1] not in str(report)
    project, task, _ = local
    req = cli(*COMPANY, "task", "request", task, "implementation", "dev")
    cli(*PERSONAL, "task", "approve", req["id"], req["fingerprint"], "fixture", denied=True)
    cli(*COMPANY, "task", "approve", req["id"], req["fingerprint"], "fixture")
    cli(*COMPANY, "task", "record", req["id"])
    cli(*COMPANY, "task", "submit", task, "fixture")
    cli(*COMPANY, "task", "review", task, "reviewer", "fixture", "pass", "fixture")
    cli(*COMPANY, "task", "request", task, "commit", "target", denied=True)
    assert cli(*COMPANY, "task", "finish", task)["state"] == "completed"
    cli(*COMPANY, "pool", "add", "demo", "claude", "--role", "pm")
    assert not cli(*PERSONAL, "pool", "list")["agents"]
    assert personal.read_bytes() == before


@pytest.mark.parametrize(
    "args",
    [
        ("herdr", "check"),
        ("herdr", "agents"),
        ("pool", "list", "--source", "herdr"),
        ("pool", "recommend", "task", "coder", "--source", "herdr"),
        ("pool", "assign", "task", "coder", "dev"),
        (
            "git",
            "commit",
            "p",
            "t",
            "repo",
            "wt",
            "feature/x",
            "test",
            "approval",
            "fp",
            "--file",
            "x",
        ),
        (
            "checkpoint",
            "save",
            "p",
            "t",
            "--completed",
            "ok",
            "--next",
            "ok",
            "--worktree",
            "wt",
        ),
    ],
)
def test_offline_denial_before_io(tmp_path, offline, args):
    cli(*COMPANY, *args, denied=True)
    assert not (tmp_path / "local").exists()


def test_model_and_policy(tmp_path, offline):
    assert cli(*COMPANY, "herdr", "agents", "--mock")["source"] == "mock"
    for flags in (PERSONAL, COMPANY):
        assert cli(*flags, "local-model")["capability"] == "unavailable"
        result = cli(*flags, "local-model", "--mock")
        assert result["capability"] == "simulated"
        for key in (
            "inference_enabled",
            "model_loaded",
            "paid_fallback",
            "external_transmission",
        ):
            assert not result[key]
    policy = tmp_path / "settings.toml"
    policy.write_text('workflow="remote"\ngit_policy="write"\n')
    root = tmp_path / "project"
    root.mkdir()
    cli(*COMPANY, "project", "add", root, "--settings", policy, "--json", denied=True)
    assert not (tmp_path / "local").exists()
    with profiles.select("company"):
        with pytest.raises(herdr.HerdrError, match="profile_offline"):
            herdr.HerdrAdapter()
        with pytest.raises(ValueError):
            with profiles.select("personal"):
                pytest.fail("profile changed")


@pytest.mark.parametrize(
    ("from_profile", "to_profile"), [("personal", "company"), ("company", "personal")]
)
def test_swapped_database_rejected(offline, from_profile, to_profile):
    source = path_for(from_profile)
    target = path_for(to_profile)
    with profiles.select(from_profile), registry(source) as db:
        expected = APP_ID if from_profile == "personal" else COMPANY_APP_ID
        assert db.execute("PRAGMA application_id").fetchone()[0] == expected
    target.parent.mkdir(parents=True)
    shutil.copyfile(source, target)
    raw = source.read_bytes()
    with profiles.select(to_profile):
        for path in (source, target):
            for operation in (read_registry, registry):
                with pytest.raises(ValueError), operation(path):
                    pytest.fail("wrong profile accepted")
    assert source.read_bytes() == target.read_bytes() == raw


def test_link_overlap_and_import(tmp_path, offline):
    personal = path_for("personal")
    with registry(personal):
        pass
    company = path_for("company")
    company.parent.mkdir(parents=True)
    os.link(personal, company)
    before = personal.read_bytes()
    cli(*COMPANY, "dashboard", "--json", denied=True)
    cli(*PERSONAL, "project", "list", "--json", denied=True)
    company.unlink()
    with profiles.select("company"):
        with pytest.raises(ValueError):
            projects.register(personal.parent, None, 50, {})
        with pytest.raises(ValueError):
            projects.read_settings(personal)
    assert personal.read_bytes() == before


def test_redirected_company_folder(tmp_path, offline):
    directory = path_for("company").parent.parent
    directory.parent.mkdir(parents=True)
    target = tmp_path / "unrelated"
    target.mkdir()
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(directory))
    else:
        directory.symlink_to(target, target_is_directory=True)
    cli(*COMPANY, "project", "list", "--json", denied=True)
    assert not list(target.iterdir())


def test_personal_upgrade_only(offline):
    personal = path_for("personal")
    personal.parent.mkdir(parents=True)
    with closing(sqlite3.connect(personal)) as db, db:
        db.execute(f"PRAGMA application_id={APP_ID}")
        db.execute("PRAGMA user_version=1")
        db.execute("CREATE TABLE projects(id TEXT PRIMARY KEY,active INTEGER)")
        db.execute("INSERT INTO projects VALUES('existing',1)")
    raw = personal.read_bytes()
    assert cli(*COMPANY, "project", "list", "--json") == []
    assert personal.read_bytes() == raw
    company = path_for("company")
    saved = company.read_bytes()
    assert cli("task", "create", "existing", "offline", "scope")["project_id"] == "existing"
    assert company.read_bytes() == saved
    with read_registry(personal) as db:
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_recovery_and_mock_are_local(tmp_path, offline):
    root = tmp_path / "sandbox"
    root.mkdir()
    key = cli(*COMPANY, "project", "add", root, "--json")["id"]
    task = cli(*COMPANY, "task", "create", key, "offline", "scope")["id"]
    before = path_for("company").read_bytes()
    report = cli(*COMPANY, "recovery", "inspect", key, task, "--source", "herdr")
    assert report["observation"] == "failed" and not report["execution_authorized"]
    assert before == path_for("company").read_bytes()
    assert not database_path().exists()


def test_cross_profile_process(tmp_path):
    if os.environ.get("AGENTPILOT_TEST_EXE") == "1":
        exe = tmp_path / "AgentPilot.exe"
        shutil.copyfile(Path(__file__).resolve().parents[1] / "dist" / exe.name, exe)
        entry = [exe]
    elif os.name == "nt":
        entry = [Path(sys.executable).with_name("agentpilot.exe")]
    else:
        entry = [sys.executable, "-IB", "-m", "agentpilot"]
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "LOCALAPPDATA") if k in os.environ}
    env.update(PATH="", TEMP=str(tmp_path), TMP=str(tmp_path), PYTHONUTF8="1")

    def run(*args, denied=False):
        result = subprocess.run(
            [*entry, *args],
            env=env,
            cwd=tmp_path,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
        )
        assert result.returncode == (2 if denied else 0)
        if not denied:
            return json.loads(result.stdout)

    root = tmp_path / "합성 로컬"
    root.mkdir()
    key = run(*COMPANY, "project", "add", root, "--json")["id"]
    task = run(*COMPANY, "task", "create", key, "목표", "합성")["id"]
    assert not run("dashboard", "--json")["projects"]
    assert not database_path().exists()
    before = path_for("company").read_bytes()
    env["AGENTPILOT_PROFILE"] = "company"
    assert run("dashboard", "--json")["projects"][0]["tasks"][0]["id"] == task
    assert run("local-model", "--mock")["capability"] == "simulated"
    run(*PERSONAL, "project", "list", "--json", denied=True)
    run("herdr", "check", denied=True)
    assert not database_path().exists()
    assert before == path_for("company").read_bytes() and not list(root.iterdir())
