import json
import sqlite3
import sys

import typer

from agentpilot import handoffs
from agentpilot.pool import Role

app = typer.Typer(no_args_is_help=True, help="Local summaries only. No agent interaction.")


def output(operation, *args, **kwargs):
    try:
        data = operation(*args, **kwargs)
    except (ValueError, OSError, sqlite3.Error) as exc:
        message = str(exc) if type(exc) is ValueError else "Handoff registry unavailable"
        typer.echo(json.dumps({"error": message}), err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(data, indent=2, ensure_ascii=not sys.stdout.isatty()))


@app.command()
def create(
    project: str,
    task: str,
    checkpoint: str,
    role: Role,
    changes: str | None = None,
    decision: str | None = None,
    verification: str | None = None,
    limitations: str | None = None,
    review_request: str | None = None,
    prohibited: str | None = None,
):
    """Create a local handoff. Use brief summaries without logs, secrets or session data."""
    output(
        handoffs.create,
        project,
        task,
        checkpoint,
        role,
        changes=changes,
        decision=decision,
        verification=verification,
        limitations=limitations,
        review_request=review_request,
        prohibited=prohibited,
    )


@app.command("list")
def listing(project: str, task: str):
    """List handoffs for one task, newest first."""
    output(handoffs.history, project, task)


@app.command()
def show(project: str, task: str, handoff: str):
    """Compare saved context and current approval status without modifying either."""
    output(handoffs.show, project, task, handoff)
