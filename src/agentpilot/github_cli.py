import json
import sqlite3

import typer

from agentpilot import github

app = typer.Typer(no_args_is_help=True, help="Offline GitHub evidence. No remote operations.")


def output(operation):
    try:
        result = operation()
    except (ValueError, OSError, sqlite3.Error) as exc:
        typer.echo(
            json.dumps({"error": "Invalid target or local workflow unavailable"}), err=True
        )
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(result, indent=2))


@app.command()
def inspect(
    repo: str,
    head: str,
    sha: str,
    base: str = "main",
    pr: int | None = None,
    source: github.Source = "offline",
):
    """Compare owner/repo, branches, full commit SHA and optional PR number to a fixture."""
    output(lambda: github.inspect(github.Target(repo, head, sha, base, pr), source))


@app.command()
def plan(
    project: str,
    task: str,
    repo: str,
    head: str,
    sha: str,
    base: str = "main",
    pr: int | None = None,
    source: github.Source = "offline",
):
    """Show the local workflow gate and blockers. Cannot authorize or perform it."""
    output(lambda: github.plan(project, task, github.Target(repo, head, sha, base, pr), source))
