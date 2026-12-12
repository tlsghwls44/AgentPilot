"""Safe CLI projections of an in-memory inventory."""

import json
from dataclasses import asdict
from typing import Annotated

import typer

from agentpilot.agents import AgentSnapshot, InventoryReader, PaneSnapshot
from agentpilot.herdr import HerdrAdapter, HerdrError
from agentpilot.mock import MockAdapter

app = typer.Typer(no_args_is_help=True, help="Inspect local Herdr without controlling agents.")
Timeout = Annotated[int, typer.Option(min=1, max=60, help="Seconds per Herdr command.")]


def output(kind: str, mock: bool, timeout: int):
    try:
        if kind == "check":
            typer.echo(json.dumps(asdict(HerdrAdapter(timeout).check())))
            return
        reader: InventoryReader = MockAdapter() if mock else HerdrAdapter(timeout)
        items = {
            "workspaces": reader.list_workspaces,
            "panes": reader.list_panes,
            "agents": reader.list_agents,
        }[kind]()
        rows = []
        for item in items:
            row = {"workspace_id": item.workspace_id, "state": item.state}
            if isinstance(item, PaneSnapshot | AgentSnapshot):
                row.update(pane_id=item.pane_id, has_session_id=item.session_id is not None)
            if isinstance(item, AgentSnapshot):
                row.update(quota=item.quota)
            rows.append(row)
        typer.echo(json.dumps({"source": "mock" if mock else "herdr", kind: rows}))
    except HerdrError as exc:
        typer.echo(json.dumps({"error": str(exc)}), err=True)
        raise typer.Exit(2) from exc


@app.command()
def check(timeout: Timeout = 5):
    """Check the local CLI version and bundled schema without querying the server."""
    output("check", False, timeout)


@app.command()
def workspaces(mock: bool = False, timeout: Timeout = 5):
    """List workspace IDs and states."""
    output("workspaces", mock, timeout)


@app.command()
def panes(mock: bool = False, timeout: Timeout = 5):
    """List panes without terminal content or paths."""
    output("panes", mock, timeout)


@app.command()
def agents(mock: bool = False, timeout: Timeout = 5):
    """List agent locations and states without names or session values."""
    output("agents", mock, timeout)
