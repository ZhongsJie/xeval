"""Inspect maintained Suite membership without acquiring runtime connections."""

from pathlib import Path

import typer

from xeval.cli.presentation import print_data
from xeval.config.errors import ConfigurationError
from xeval.config.suites import load_suite

suite_app = typer.Typer(no_args_is_help=True, help="Validate and inspect versioned Suites.")


@suite_app.command("show")
def show_suite(path: Path, json_output: bool = typer.Option(False, "--json")) -> None:
    """Resolve a Suite and show its definition and selected Task metadata."""
    try:
        definition, tasks = load_suite(path)
    except ConfigurationError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(2) from error
    print_data(
        {
            "suite": definition.model_dump(mode="json"),
            "tasks": [task.model_dump(mode="json") for task in tasks],
        },
        json_output,
    )


@suite_app.command("validate")
def validate_suite(path: Path, json_output: bool = typer.Option(False, "--json")) -> None:
    """Validate explicit membership, Task definitions and pinned scoring templates."""
    try:
        definition, tasks = load_suite(path)
    except ConfigurationError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(2) from error
    print_data({"valid": True, "suite_id": definition.id, "count": len(tasks)}, json_output)
