import json
import sqlite3
from typing import Literal

import typer

from agentpilot.herdr import HerdrAdapter
from agentpilot.mock import MockAdapter
from agentpilot.recovery import inspect_task

app = typer.Typer(no_args_is_help=True, help="Inspect possible interruptions without resuming.")


@app.command()
def inspect(project: str, task: str, source: Literal["offline", "mock", "herdr"] = "offline"):
    """Check one implementation. An inventory cannot certify an interrupted run."""
    readers = {
        "offline": None,
        "mock": lambda: MockAdapter().list_agents(),
        "herdr": lambda: HerdrAdapter().list_agents(),
    }
    try:
        report = inspect_task(project, task, readers[source])
    except (ValueError, sqlite3.Error, OSError) as exc:
        typer.echo(json.dumps({"error": "Task or registry unavailable"}), err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps({"source": source, **report}, indent=2))
