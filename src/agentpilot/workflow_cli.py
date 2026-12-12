"""Local workflow CLI. All output is JSON, including approval snapshots."""

import json
import sqlite3
import sys
from typing import Literal

import typer

from agentpilot.storage import database_path, registry
from agentpilot.workflow import Workflow

app = typer.Typer(
    no_args_is_help=True, help="Record local workflow events. No external actions."
)


def run(operation):
    try:
        with registry(database_path()) as db:
            result = operation(Workflow(db))
    except (OSError, sqlite3.Error, ValueError) as exc:
        typer.echo(f"Workflow error: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(result, ensure_ascii=not sys.stdout.isatty(), indent=2))


@app.command()
def create(project: str, title: str, scope: str):
    """Create a draft with scope and acceptance criteria."""
    run(lambda w: w.create(project, title, scope))


@app.command("list")
def listing(project: str):
    """List persisted tasks, including unfinished work."""
    run(lambda w: w.records(project, "tasks"))


@app.command()
def show(task: str):
    run(lambda w: w.task(task))


@app.command()
def revise(task: str, scope: str):
    """Start a new draft revision and invalidate any open approval."""
    run(lambda w: w.revise(task, scope))


@app.command()
def decision(project: str, summary: str, rationale: str):
    run(lambda w: w.decision(project, summary, rationale))


@app.command()
def decisions(project: str):
    run(lambda w: w.records(project, "decisions"))


@app.command()
def audit(project: str):
    run(lambda w: w.records(project, "audit"))


@app.command()
def approvals(project: str):
    run(lambda w: w.records(project, "approvals"))


@app.command()
def request(task: str, action: str, target: str):
    """Request implementation (coder ID), commit, push, pr or merge (exact target)."""
    run(lambda w: w.request(task, action, target))


@app.command()
def approve(approval: str, fingerprint: str, reason: str):
    """Owner only. Confirm the full fingerprint of a reviewed request."""

    def confirm(w):
        if w.approval(approval)["fingerprint"] != fingerprint:
            raise ValueError("Fingerprint does not match")
        return w.resolve(approval, approve=True, reason=reason)

    run(confirm)


@app.command()
def reject(approval: str, reason: str):
    """Owner only. Decline the request and return to the prior state."""
    run(lambda w: w.resolve(approval, approve=False, reason=reason))


@app.command()
def record(approval: str):
    """Consume approval and record implementation start or a completed Git action."""
    run(lambda w: w.record(approval))


@app.command()
def submit(task: str, artifact: str):
    """Submit a stable artifact reference for independent review."""
    run(lambda w: w.submit(task, artifact))


@app.command()
def review(
    task: str, reviewer: str, artifact: str, verdict: Literal["pass", "rework"], reason: str
):
    """Record a review against the exact submitted artifact reference."""
    run(lambda w: w.review(task, reviewer, artifact, passed=verdict == "pass", reason=reason))


@app.command()
def finish(task: str):
    """Close a verified or committed local task."""
    run(lambda w: w.finish(task))
