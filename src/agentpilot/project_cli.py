import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from agentpilot import projects

app = typer.Typer(no_args_is_help=True, help="Manage local projects without running agents.")
Json = Annotated[bool, typer.Option("--json")]
Priority = Annotated[int, typer.Option(min=0, max=100)]
Settings = Annotated[Path | None, typer.Option(help="Import a complete project TOML policy.")]


@contextmanager
def errors():
    try:
        yield
    except (OSError, ValueError, sqlite3.Error) as exc:
        typer.echo(f"Project error: {exc}", err=True)
        raise typer.Exit(2) from exc


def emit(value: dict | list, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(value))
    elif isinstance(value, list):
        if not value:
            typer.echo("No matching projects.")
        for item in value:
            state = "active" if item["active"] else "inactive"
            typer.echo(f"{item['id']}  {state}  {item['priority']:3}  {item['name']}")
    else:
        typer.echo(json.dumps(value, indent=2, ensure_ascii=False))


@app.command()
def add(
    path: Path,
    name: str | None = None,
    priority: Priority = 50,
    settings: Settings = None,
    as_json: Json = False,
) -> None:
    """Register an existing directory or Git checkout root."""
    with errors():
        policy = projects.read_settings(settings) if settings else {}
        emit(projects.register(path, name, priority, policy), as_json)


@app.command("list")
def listing(
    include_inactive: Annotated[bool, typer.Option("--all")] = False,
    as_json: Json = False,
) -> None:
    """List active projects by descending priority."""
    with errors():
        emit(projects.list_projects(include_inactive), as_json)


@app.command()
def show(project_id: str, as_json: Json = False) -> None:
    """Show a saved record, even when the checkout is unavailable."""
    with errors():
        emit(projects.project(project_id), as_json)


@app.command()
def update(
    project_id: str,
    name: str | None = None,
    priority: Annotated[int | None, typer.Option(min=0, max=100)] = None,
    settings: Settings = None,
    as_json: Json = False,
) -> None:
    """Change metadata. Providing --settings replaces the complete policy."""
    with errors():
        if name is None and priority is None and settings is None:
            raise ValueError("Specify --name, --priority or --settings")
        policy = projects.read_settings(settings) if settings else None
        emit(
            projects.project(project_id, name=name, priority=priority, settings=policy), as_json
        )


@app.command()
def deactivate(project_id: str, as_json: Json = False) -> None:
    """Hide a project without deleting its record or files."""
    with errors():
        emit(projects.project(project_id, active=False), as_json)


@app.command()
def activate(project_id: str, as_json: Json = False) -> None:
    """Restore a project to the active list."""
    with errors():
        emit(projects.project(project_id, active=True), as_json)
