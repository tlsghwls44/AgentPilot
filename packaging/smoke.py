"""Run a copied EXE outside the checkout with no Python on PATH."""

import argparse
import json
import os
import runpy
import shutil
import subprocess
import tempfile
import time
import tomllib
from pathlib import Path
from zipfile import ZipFile

repo = Path(__file__).resolve().parents[1]
version = tomllib.loads((repo / "pyproject.toml").read_text("utf-8"))["project"]["version"]
if not __debug__:
    raise RuntimeError("Smoke tests require assertions")
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--from-zip", action="store_true", help="Check and test the local ZIP.")
options = parser.parse_args()

with tempfile.TemporaryDirectory(prefix="AgentPilot 한글 ") as directory:
    root = Path(directory)
    exe = root / "AgentPilot.exe"
    built = repo / "dist" / exe.name
    if options.from_zip:
        portable = runpy.run_path(str(repo / "packaging" / "portable.py"))
        portable["verify"](built.parent)
        with ZipFile(built.parent / portable["ARCHIVE"]) as bundle:
            payload = bundle.read(exe.name)
        assert payload == built.read_bytes()
        exe.write_bytes(payload)
    else:
        shutil.copyfile(built, exe)
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "TEMP", "TMP")}
    env.update(PATH="", LOCALAPPDATA=str(root), PYTHONUTF8="1", TEMP=str(root), TMP=str(root))

    def run(*args):
        output = subprocess.check_output(
            [str(exe), *args], cwd=root, env=env, timeout=60, stdin=subprocess.DEVNULL
        )
        try:
            return output.decode("utf-8")
        except UnicodeDecodeError:
            return output.decode("mbcs")  # Redirected Windows output may use ANSI.

    assert run("--version").strip() == f"AgentPilot {version}"
    assert "status" in run("--help")
    assert "exhausted" in run("demo")
    assert json.loads(run("herdr", "agents", "--mock"))["source"] == "mock"
    assert json.loads(run("status", "--json"))["data_root"] == str(root / "AgentPilot")
    company = json.loads(run("--profile", "company", "status", "--json"))
    assert company["company_restrictions"] and not company["paid_fallback"]
    assert company["data_root"] == str(root / "AgentPilot" / "profiles" / "company")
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
    run("pool", "add", "sample", "claude", "--role", "pm", "--alias", "mock-a")
    assert not json.loads(run("pool", "list"))["agents"][0]["available"]
    candidates = json.loads(run("pool", "candidates", "pm", "--source", "mock"))
    assert candidates["source"] == "mock" and candidates["agents"][0]["available"]
    preview_task = json.loads(run("task", "create", item["id"], "draft", "example"))
    result = json.loads(run("pool", "recommend", preview_task["id"], "pm", "--source", "mock"))
    assert [a["id"] for a in result["recommended"]] == ["sample"]
    assert json.loads(run("task", "approvals", item["id"])) == [request]
    assert json.loads(run("pool", "assignments")) == []
    key = (item["id"], task["id"])
    saved = json.loads(run("checkpoint", "save", *key, "--completed", "설계", "--next", "검토"))
    db = root / "AgentPilot" / "data" / "agentpilot.db"
    before = db.read_bytes()
    restored = json.loads(run("checkpoint", "restore", *key))
    assert restored["saved"]["id"] == saved["id"]
    assert restored["saved"]["notes"]["next_step"] == "검토"
    assert restored["current"]["approval"]["status"] == "pending"
    assert db.read_bytes() == before
    handoff = json.loads(
        run(
            "handoff",
            "create",
            *key,
            saved["id"],
            "reviewer",
            "--review-request",
            "경계 조건 확인",
        )
    )
    before = db.read_bytes()
    view = json.loads(run("handoff", "show", *key, handoff["id"]))
    assert view["user_notes"]["role_focus"]["review_request"] == "경계 조건 확인"
    assert view["current"]["pending_request"]["id"] == request["id"]
    assert view["checkpoint"]["historical_implementation_approval"] is None
    assessment = json.loads(run("recovery", "inspect", *key, "--source", "mock"))
    assert assessment["decision"] == "user_confirmation_required"
    assert assessment["read_only"] and not assessment["execution_authorized"]
    assert "missing_assignment" in assessment["reasons"]
    fixture = ("sample/agentpilot", "feature/demo", "a" * 40, "--pr", "17")
    failed = json.loads(run("github", "inspect", *fixture, "--source", "mock-failed"))
    assert failed["simulated"] and failed["evidence"]["ci"] == "failed"
    preview = json.loads(run("github", "plan", *key, *fixture, "--source", "mock"))
    assert preview["evidence"]["ci"] == "passed" and preview["live_status"] == "unknown"
    assert not preview["remote_actions_allowed"] and preview["decision"] == "blocked"
    assert "local_commit_unverified" in preview["blockers"]
    board = json.loads(run("dashboard", "--project", item["id"], "--json"))
    assert board["read_only"] and board["quota"] == "unknown"
    assert board["projects"][0]["pending"] == 1
    assert "승인 대기" in run("dashboard")
    pm = json.loads(run("dashboard", "--pm", "--project", item["id"], "--json"))["projects"][0]
    assert len(pm["owner_queue"]) == 1 and pm["owner_queue"][0]["id"] == task["id"]
    assert pm["tasks"][0]["next_step"] == "검토" and pm["tasks"][0]["scope"] == "로컬 테스트"
    assert "가용성 미확인" in run("dashboard", "--roles")
    offline = json.loads(run("pool", "pm-plan", *key, handoff["id"]))
    assert offline["decision"] == "blocked" and not offline["transfer_authorized"]
    now = int(time.time())
    packet = {
        "rate_limits": {
            k: {"used_percentage": 100, "resets_at": now + 600}
            for k in ("five_hour", "seven_day")
        },
        "ignored": "private",
    }
    usage = json.loads(
        subprocess.check_output(
            [str(exe), "pool", "claude-usage", str(now)],
            input=json.dumps(packet).encode(),
            cwd=root,
            env=env,
            timeout=60,
        )
    )
    assert usage["status"] == "unconfirmed" and "private" not in str(usage)
    assert db.read_bytes() == before
    assert not list(target.iterdir())
    print("Standalone CLI smoke passed", "(verified ZIP)" if options.from_zip else "(EXE)")
