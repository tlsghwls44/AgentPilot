import json
import sqlite3
import sys
from pathlib import Path
from typing import Annotated

import typer

from agentpilot import checkpoints

app = typer.Typer(no_args_is_help=True, help="Save and inspect local task checkpoints.")


def output(operation, *args):
    try:
        data = operation(*args)
    except (ValueError, OSError, sqlite3.Error) as exc:
        error = str(exc) if type(exc) is ValueError else "Checkpoint registry unavailable"
        typer.echo(json.dumps({"error": error}), err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(data, indent=2, ensure_ascii=not sys.stdout.isatty()))


@app.command()
def save(
    project: str,
    task: str,
    completed: Annotated[str, typer.Option("--completed")],
    next_step: Annotated[str, typer.Option("--next")],
    worktree: Annotated[Path | None, typer.Option("--worktree")] = None,
):
    """Append a local checkpoint. Supply short notes without secrets or transcripts."""
    output(checkpoints.save, project, task, completed, next_step, worktree)


@app.command("compare-git")
def compare_git(
    project: str,
    task: str,
    checkpoint: str,
    worktree: Annotated[Path, typer.Option("--worktree")],
):
    """Compare the latest explicit checkout baseline. Does not authorize resume."""
    output(checkpoints.compare_git, project, task, checkpoint, worktree)


@app.command("list")
def listing(project: str, task: str):
    """List historical checkpoint metadata, newest first."""
    output(checkpoints.history, project, task)


@app.command()
def show(project: str, task: str, checkpoint: str):
    """Read one historical checkpoint. Saved approvals grant no authority."""
    output(checkpoints.show, project, task, checkpoint)


@app.command()
def restore(project: str, task: str, checkpoint: str | None = None):
    """Compare the latest or specified checkpoint with current state. No writes or execution."""
    output(checkpoints.restore, project, task, checkpoint)
