"""Local dashboard with a one-shot CLI and keyboard-only read-only view."""

import json
import sqlite3
import sys
from io import StringIO
from typing import Annotated

import typer
from rich.console import Console
from rich.text import Text

from agentpilot.dashboard import ACTIONS, REASONS, STATES, snapshot

STATUS = {
    "none": "없음",
    "pending": "대기",
    "approved": "승인",
    "consumed": "사용됨",
    "invalidated": "무효",
    "rejected": "거절",
    "unverified": "미확인",
    "missing": "누락",
}
ROLES = {"pm": "PM", "coder": "개발", "reviewer": "검토"}
GROUPS = {"todo": "TODO", "progress": "진행 중", "done": "완료"}


def _pm_view(text, p, selection, narrow):
    text.append(f"\n{p['name']} · 최근 기록 {p['last_activity']} UTC", style="cyan")
    tasks = p["tasks"]
    if selection is not None:
        tasks = tasks[selection[1] : selection[1] + 1]
    if "decisions" in p:
        for group, label in GROUPS.items():
            rows = [t for t in tasks if t["group"] == group]
            if not rows:
                continue
            text.append("\n" + label, style="bold green")
            for t in rows:
                _pm_task(text, t, narrow)
        text.append("\n프로젝트 결정 · 최근 5건", style="bold cyan")
        for d in p["decisions"]:
            text.append(f"\n  {d['created_at']} UTC  {d['summary']}\n  이유  {d['rationale']}")
        if not p["decisions"]:
            text.append("  기록 없음")
    else:
        for t in tasks:
            _pm_task(text, t, narrow)


def _pm_task(text, t, narrow):
    text.append(f"\n  {t['title']} · r{t['revision']}", style="bold")
    text.append_text(_detail(t, narrow))
    if "scope" in t:
        source = "기록" if t["next_source"] == "checkpoint" else "제안"
        text.append(f"\n    범위  {t['scope']}\n    다음 행동 ({source})  {t['next_step']}")
        for k, label in (
            ("decision", "인계 메모"),
            ("limitations", "한계"),
            ("prohibited", "금지"),
        ):
            if value := t.get("pm_notes", {}).get(k):
                text.append(f"\n    {label}  {value}")


def _detail(task, narrow):
    style = (
        "bold yellow"
        if task["attention"]
        else "bold cyan"
        if task["state"] in ("pending", "waiting_review")
        else "default"
    )
    approval = task["approval"]
    action = ACTIONS.get(approval["action"], "대상 미확인")
    stage = STATES[task["state"]]
    if task["state"] in ("pending", "ready"):
        stage = f"{action} 승인 {STATUS.get(approval['status'], '미확인')}"
    line = Text(f"  {task['id'][:8]}  {stage}", style=style)
    if task["state"] not in ("pending", "ready") and approval["status"] != "none":
        line.append(
            ("\n    " if narrow else "  ")
            + f"{action} 승인 {STATUS.get(approval['status'], '미확인')}",
            style="default",
        )
    line.append("\n    " if narrow else "  ·  ", style="dim")
    line.append(" / ".join(REASONS[r] for r in task["reasons"]), style="default")
    if task.get("reservations"):
        tags = [f"{ROLES.get(a['role'], '?')} {a['provider']}" for a in task["reservations"]]
        line.append("\n    배정  " + " · ".join(tags), style="cyan")
    return line


def render(data, width, selection=None):
    narrow = width < 80
    text = Text()
    text.append(f"AgentPilot · {data['profile']} · 로컬 조회", style="bold cyan")
    text.append(("\n" if width < 37 else "  ") + data["read_at"][11:19] + " UTC\n", style="dim")
    text.append("실행 · 구독 잔량 · 원격 상태 미확인", style="yellow")
    projects = data["projects"]
    if not projects:
        text.append("\n등록된 프로젝트가 없습니다.", style="default")
    for index, p in enumerate(projects):
        if selection is not None and index != selection[0]:
            continue
        label = f"프로젝트 {p['id'][:8]}  우선순위 {p['priority']}"
        if not p["active"]:
            label += "  비활성"
        text.append("\n\n" + label, style="bold")
        text.append(
            ("\n" if width < 46 else "   ")
            + f"완료 {p['completed']}/{p['total']}   배정 {p['reserved']}",
            style="green",
        )
        text.append(f"\n승인 대기 {p['pending']}   검토 대기 {p['review']}", style="cyan")
        text.append(
            ("\n" if width < 39 else "   ") + f"확인 필요 {p['attention']}", style="yellow"
        )
        if not p["tasks"]:
            text.append("\n  등록된 작업 없음", style="dim")
        if data.get("view") == "pm":
            _pm_view(text, p, selection, narrow)
        for j, t in enumerate(p["tasks"] if data.get("view") != "pm" else []):
            if selection is not None and j != selection[1]:
                continue
            text.append("\n")
            if data.get("view") == "roles":
                text.append(f"  {t['id'][:8]} · 가용성 미확인")
                for role, label in ROLES.items():
                    assigned = next((a for a in t["reservations"] if a["role"] == role), None)
                    value = (
                        f"{assigned['agent']} ({assigned['provider']})"
                        if assigned
                        else "미배정"
                    )
                    if assigned and not assigned["revision_matches"]:
                        value += " (이전 버전)"
                    text.append(f"\n    {label}  {value}")
            else:
                text.append_text(_detail(t, narrow))
        if selection is not None:
            text.append(
                f"\n\n프로젝트 {index + 1}/{len(projects)}   "
                f"작업 {selection[1] + 1 if p['tasks'] else 0}/{len(p['tasks'])}",
                style="dim",
            )
    if selection is not None:
        text.append("\np/n 프로젝트   k/j 작업\nr 다시 읽기    q 종료", style="bold cyan")
    return text


def _retain_selection(old, new, i, j):
    if old:
        for index, row in enumerate(new):
            if row["id"] == old[i]["id"]:
                if old[i]["tasks"]:
                    current = old[i]["tasks"][j]["id"]
                    for offset, task in enumerate(row["tasks"]):
                        if task["id"] == current:
                            return index, offset
                return index, 0
    return 0, 0


def interactive(console, project, view="default"):
    data = snapshot(project, view, detail=True)
    offset = 0
    i = j = 0
    with console.screen(hide_cursor=True) as screen:
        while True:
            page = render(data, console.width, (i, j))
            if view != "default":
                lines = page.wrap(console, console.width)
                height = max(1, console.height - 1)
                offset = min(offset, max(0, len(lines) - height))
                page = Text("\n").join(lines[offset : offset + height])
                page.append("\nu/d 스크롤 · q 종료", style="cyan")
            screen.update(page)
            key = typer.getchar()
            if key in ("q", "Q", "\x1b", ""):
                return
            projects = data["projects"]
            if key in ("u", "d"):
                offset = max(0, offset + (1 if key == "d" else -1) * max(1, console.height - 2))
                continue
            offset = 0
            if key == "r":
                data = snapshot(project, view, detail=True)
                i, j = _retain_selection(projects, data["projects"], i, j)
            elif projects and key in ("n", "p"):
                i = (i + (1 if key == "n" else -1)) % len(projects)
                j = 0
            elif projects and key in ("j", "k"):
                j = (j + (1 if key == "j" else -1)) % max(1, len(projects[i]["tasks"]))


def dashboard(
    pm: Annotated[
        bool,
        typer.Option(
            "--pm", help="Show local planning text. Add --project for scope and decisions."
        ),
    ] = False,
    roles: Annotated[
        bool, typer.Option("--roles", help="Show reservations separately.")
    ] = False,
    project: Annotated[
        str | None, typer.Option("--project", help="One exact project UUID.")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    tui: Annotated[
        bool, typer.Option("--tui", help="Browse locally. Press q to exit.")
    ] = False,
):
    """Read local progress, approvals and reservations. No live connections."""
    try:
        if pm and roles:
            raise ValueError
        view = "pm" if pm else "roles" if roles else "default"
        if tui and (as_json or not sys.stdin.isatty() or not sys.stdout.isatty()):
            raise ValueError
        if tui:
            interactive(Console(), project, view)
            return
        data = snapshot(project, view)
        if as_json:
            typer.echo(json.dumps(data))
        elif not sys.stdout.isatty():
            # Frozen Windows apps may use a local code page for redirected streams.
            buffer = StringIO()
            console = Console(file=buffer, force_terminal=False, color_system=None)
            console.print(render(data, console.width))
            typer.echo(buffer.getvalue().encode("utf-8"), nl=False)
        else:
            console = Console()
            console.print(render(data, console.width))
    except (EOFError, KeyboardInterrupt):
        return
    except (OSError, sqlite3.Error, ValueError, LookupError, TypeError, AttributeError) as exc:
        message = "대시보드 조회 실패. 프로젝트 ID, 로컬 DB 버전 또는 터미널 모드를 확인하세요."
        if as_json:
            message = json.dumps({"error": "dashboard_unavailable"})
        typer.echo(message if sys.stderr.isatty() else message.encode("utf-8"), err=True)
        raise typer.Exit(2) from exc
