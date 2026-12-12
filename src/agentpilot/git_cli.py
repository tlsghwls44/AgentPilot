"""Explicit local Git operations only."""

import json
import sqlite3
import subprocess
from pathlib import Path
from typing import Annotated

import typer

from agentpilot import local_commit
from agentpilot.git_snapshot import Unavailable

app = typer.Typer(
    no_args_is_help=True, help="Review and commit an explicit local feature checkout."
)


def output(operation):
    try:
        report = operation()
    except Unavailable as exc:
        typer.echo(json.dumps({"error": str(exc)}), err=True)
        raise typer.Exit(2) from exc
    except (
        OSError,
        ValueError,
        sqlite3.Error,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        typer.echo(json.dumps({"error": "Local Git or workflow check failed"}), err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(report, indent=2))


@app.command()
def plan(
    project: str,
    task: str,
    repo: Path,
    worktree: Path,
    branch: str,
    message: str,
    file: Annotated[list[str], typer.Option("--file")],
):
    """Fingerprint exactly the staged feature. Repeat --file for every staged path."""
    spec = local_commit.Scope(project, task, repo, worktree, branch, tuple(file), message)
    output(lambda: local_commit.plan(spec))


@app.command()
def commit(
    project: str,
    task: str,
    repo: Path,
    worktree: Path,
    branch: str,
    message: str,
    approval: str,
    fingerprint: str,
    file: Annotated[list[str], typer.Option("--file")],
):
    """Apply a reviewed plan once, with its approved request ID and full fingerprint."""
    spec = local_commit.Scope(project, task, repo, worktree, branch, tuple(file), message)
    output(lambda: local_commit.commit(spec, approval, fingerprint))
