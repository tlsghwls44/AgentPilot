"""Run a copied EXE outside the checkout with no Python on PATH."""

import json
import os
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
version = tomllib.loads((repo / "pyproject.toml").read_text("utf-8"))["project"]["version"]

with tempfile.TemporaryDirectory(prefix="AgentPilot 한글 ") as directory:
    root = Path(directory)
    exe = root / "AgentPilot.exe"
    shutil.copyfile(repo / "dist" / exe.name, exe)
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "TEMP", "TMP")}
    env.update(PATH="", LOCALAPPDATA=str(root), PYTHONUTF8="1")

    def run(*args):
        return subprocess.check_output([str(exe), *args], cwd=root, env=env, timeout=60).decode(
            "utf-8", errors="replace"
        )

    assert run("--version").strip() == f"AgentPilot {version}"
    assert "status" in run("--help")
    assert "exhausted" in run("demo")
    assert json.loads(run("herdr", "agents", "--mock"))["source"] == "mock"
    assert json.loads(run("status", "--json"))["data_root"] == str(root / "AgentPilot")
    assert list(root.iterdir()) == [exe]
    target = root / "샘플 프로젝트"
    target.mkdir()
    item = json.loads(run("project", "add", str(target), "--json"))
    assert item["name"] == target.name
    assert json.loads(run("project", "list", "--json")) == [item]
    assert json.loads(run("project", "show", item["id"], "--json")) == item
    task = json.loads(run("task", "create", item["id"], "작업", "로컬 테스트"))
    request = json.loads(run("task", "request", task["id"], "implementation", "mock-a"))
    assert json.loads(run("task", "approvals", item["id"])) == [request]
    assert json.loads(run("task", "show", task["id"]))["state"] == "pending"
    assert not list(target.iterdir())
    print("Standalone CLI smoke passed")
