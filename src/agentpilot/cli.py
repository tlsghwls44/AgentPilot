import json
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from agentpilot import __version__, profiles
from agentpilot.agents import AgentReader
from agentpilot.checkpoint_cli import app as checkpoint_app
from agentpilot.dashboard_cli import dashboard
from agentpilot.git_cli import app as git_app
from agentpilot.github_cli import app as github_app
from agentpilot.handoff_cli import app as handoff_app
from agentpilot.herdr_cli import app as herdr_app
from agentpilot.local_model import inspect_model
from agentpilot.mock import MockAdapter
from agentpilot.paths import data_root
from agentpilot.pool_cli import app as pool_app
from agentpilot.project_cli import app as project_app
from agentpilot.recovery_cli import app as recovery_app
from agentpilot.storage import local_path
from agentpilot.workflow_cli import app as workflow_app

app = typer.Typer(no_args_is_help=True, add_completion=False)
app.add_typer(project_app, name="project")
app.add_typer(workflow_app, name="task")
app.add_typer(herdr_app, name="herdr")
app.add_typer(pool_app, name="pool")
app.add_typer(checkpoint_app, name="checkpoint")
app.add_typer(handoff_app, name="handoff")
app.add_typer(recovery_app, name="recovery")
app.add_typer(git_app, name="git")
app.add_typer(github_app, name="github")
app.command()(dashboard)


@app.callback(invoke_without_command=True)
def root(
    ctx: typer.Context,
    profile: Annotated[
        list[str] | None,
        typer.Option("--profile", help="personal or company, once per invocation."),
    ] = None,
    show_version: Annotated[bool, typer.Option("--version", "-V")] = False,
) -> None:
    """Manage local projects and inspect synthetic agent data."""
    try:
        if profile and len(profile) != 1:
            raise ValueError
        ctx.with_resource(profiles.select(profile[0] if profile else None))
    except ValueError:
        typer.echo(
            "Invalid, repeated or conflicting profile. Use personal or company.", err=True
        )
        raise typer.Exit(2) from None
    if show_version:
        typer.echo(f"AgentPilot {__version__}")
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())


@app.command("local-model")
def local_model(mock: Annotated[bool, typer.Option("--mock")] = False):
    """Show the local model boundary. Only an in-memory mock is available."""
    typer.echo(json.dumps(inspect_model(mock=mock)))


@app.command()
def status(as_json: Annotated[bool, typer.Option("--json")] = False) -> None:
    """Show local defaults without creating storage or contacting providers."""
    try:
        location = data_root()
        # Validate without changing the spelling of Windows short paths in status.
        local_path(location)
    except (OSError, ValueError) as exc:
        typer.echo("Invalid LOCALAPPDATA storage location", err=True)
        raise typer.Exit(2) from exc

    values = {
        "profile": profiles.current(),
        "company_restrictions": profiles.restricted(),
        "paid_fallback": False,
        "data_root": str(location),
        "telemetry": False,
        "external_transmission": False,
        "live_agents_enabled": False,
    }
    if as_json:
        typer.echo(json.dumps(values))
        return

    table = Table(title="AgentPilot · Local settings")
    table.add_column("Setting")
    table.add_column("Value")
    for name, value in values.items():
        table.add_row(name, str(value))
    Console(markup=False).print(table)


def display_agents(reader: AgentReader) -> None:
    table = Table("Agent", "State", "Quota", title="Simulation · synthetic data only")
    for agent in reader.list_agents():
        table.add_row(agent.name, agent.state.value, agent.quota.value)
    Console(markup=False).print(table)


@app.command()
def demo() -> None:
    """Show a mock pool. No real agents are started."""
    display_agents(MockAdapter())


def main() -> None:
    app(prog_name="agentpilot")
