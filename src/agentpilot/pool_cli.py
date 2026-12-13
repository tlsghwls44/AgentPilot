"""Global inventory CLI. Output is intentionally restricted to registered metadata."""

import json
import sqlite3
import sys
from typing import Annotated, Literal

import typer

from agentpilot import assignments, pm, pool, quota
from agentpilot.herdr import HerdrAdapter, HerdrError
from agentpilot.mock import MockAdapter, QuotaScenario
from agentpilot.pool import Provider, Role
from agentpilot.profiles import restricted

app = typer.Typer(no_args_is_help=True, help="Inspect and manually reserve registered agents.")
Source = Literal["offline", "mock", "herdr"]


def output(operation):
    try:
        data = operation()
    except HerdrError as exc:
        typer.echo(json.dumps({"error": str(exc)}), err=True)
        raise typer.Exit(2) from exc
    except (OSError, sqlite3.Error, ValueError) as exc:
        message = str(exc) if type(exc) is ValueError else "Registry unavailable"
        typer.echo(json.dumps({"error": message}), err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(data, indent=2))


@app.command()
def providers():
    """Show supported providers, registrations and counts."""
    output(pool.providers)


@app.command("add-provider")
def add_provider(provider: Provider):
    output(lambda: pool.register_provider(provider))


@app.command()
def add(
    agent_id: str,
    provider: Provider,
    role: Annotated[list[Role], typer.Option()],
    alias: str | None = None,
):
    """Register an agent with repeatable --role and an optional existing Herdr alias."""
    output(lambda: pool.register(agent_id, provider, role, alias))


def observations(source: Source):
    snapshots = None
    error = None
    if source != "offline":
        try:
            reader = MockAdapter() if source == "mock" else HerdrAdapter()
            snapshots = reader.list_agents()
        except HerdrError as exc:
            error = str(exc)
    return snapshots, error


def inventory(source: Source, role=None, project=None):
    if source == "herdr" and restricted():
        raise HerdrError("profile_offline")
    agents = pool.registrations(role, project)
    snapshots, error = observations(source)
    return {
        "source": source,
        "error": error,
        "agents": [
            pool.observe(agent, snapshots, failed=error is not None) for agent in agents
        ],
    }


@app.command("list")
def listing(source: Source = "offline"):
    """List registrations, optionally comparing them with one fresh snapshot."""
    output(lambda: inventory(source))


@app.command()
def candidates(role: Role, source: Source = "offline", project: str | None = None):
    """List role-eligible agents, including unavailable ones and their reasons."""
    output(lambda: inventory(source, role, project))


@app.command()
def recommend(task: str, role: Role, source: Source = "offline"):
    """Preview eligible and excluded agents. No reservation, approval or execution."""

    def preview():
        if source == "herdr" and restricted():
            raise HerdrError("profile_offline")
        snapshots, error = observations(source)
        result = assignments.recommend(task, role, snapshots, failed=error is not None)
        return {"source": source, "error": error, **result}

    output(preview)


@app.command("claude-usage")
def claude_usage(observed_at: int):
    """Read one status JSON on stdin with its observation epoch. Does not save it."""
    if sys.stdin.isatty():
        raise typer.BadParameter("Pipe one JSON object")
    output(lambda: pm.read_status(sys.stdin.buffer, observed_at))


@app.command("pm-plan")
def pm_plan(
    project: str, task: str, handoff: str, source: Literal["offline", "mock"] = "offline"
):
    """Rehearse a local PM handoff. No live transfer or approval inheritance."""
    output(lambda: pm.preview(project, task, handoff, source))


@app.command("handoff-plan")
def handoff_plan(
    project: str,
    task: str,
    checkpoint: str,
    source: Literal["offline", "mock", "mock-failure"] = "offline",
):
    """Preview a coder change with offline or synthetic evidence. Never contacts providers."""
    reader = None if source == "offline" else QuotaScenario(failed=source == "mock-failure")
    output(
        lambda: {
            "source": source,
            "simulated": reader is not None,
            **quota.plan(project, task, checkpoint, reader),
        }
    )


@app.command()
def assign(task: str, role: Role, agent_id: str):
    """Reserve one agent after a live read-only check. Does not start work."""
    output(lambda: assignments.assign(task, role, agent_id, HerdrAdapter()))


@app.command()
def release(assignment_id: str):
    """Release the reservation only. Does not stop any process."""
    output(lambda: assignments.release(assignment_id))


@app.command("assignments")
def show_assignments(task: str | None = None, history: bool = False):
    """Show active reservations or include released ones with --history."""
    output(lambda: assignments.listing(task, history))
