"""Register offline Task discovery, validation and Grader inspection commands."""

from pathlib import Path

import typer

from xeval.application.catalog import grader_catalog, task_catalog, task_details
from xeval.cli.presentation import print_data, print_rows
from xeval.config.errors import ConfigurationError
from xeval.config.loading import load_tasks

task_app = typer.Typer(no_args_is_help=True, help="Discover, inspect and validate Tasks offline.")
grader_app = typer.Typer(no_args_is_help=True, help="Inspect built-in Graders offline.")


@task_app.command("validate")
def validate(
    path: Path,
    json_output: bool = typer.Option(False, "--json", help="Print machine-readable JSON."),
) -> None:
    """Validate Tasks, templates and unique IDs without contacting services."""
    try:
        tasks = load_tasks(path)
    except ConfigurationError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(2) from error
    if json_output:
        print_data({"valid": True, "count": len(tasks)}, True)
    else:
        typer.echo(f"Valid: {len(tasks)} task(s)")


@task_app.command("list")
def list_tasks(
    path: Path,
    search: str = typer.Option("", help="Match Task ID or name."),
    tags: list[str] | None = typer.Option(
        None, "--tag", help="Require an exact tag; repeat to require all tags."
    ),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """List matching Tasks after fully validating the selected source."""
    try:
        rows = task_catalog(path, search, tags)
    except (ConfigurationError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(2) from error
    if json_output:
        print_data({"tasks": rows}, True)
    else:
        print_rows(
            rows,
            [
                ("id", "ID"),
                ("name", "Name"),
                ("tags", "Tags"),
                ("turns", "Turns"),
                ("graders", "Graders"),
                ("grader_types", "Types"),
            ],
        )


@task_app.command("show")
def show_task(
    path: Path,
    identifier: str = typer.Option(..., "--id", help="Exact Task ID."),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Inspect a complete Task and its resolved scoring templates."""
    try:
        value = task_details(path, identifier)
    except ConfigurationError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(2) from error
    print_data(value, json_output)


@grader_app.command("list")
def list_graders(json_output: bool = typer.Option(False, "--json")) -> None:
    """List deterministic scoring and the installed model template catalog."""
    try:
        rows = grader_catalog()
    except ConfigurationError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(2) from error
    if json_output:
        print_data({"graders": rows}, True)
    else:
        print_rows(rows, [("name", "Name"), ("type", "Type"), ("description", "Description")])


@grader_app.command("show")
def show_grader(name: str, json_output: bool = typer.Option(False, "--json")) -> None:
    """Show a code assertion schema or the full declared model template."""
    try:
        for grader in grader_catalog():
            if grader["name"] == name:
                print_data(grader, json_output)
                return
    except ConfigurationError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(2) from error
    typer.echo("Unknown built-in Grader", err=True)
    raise typer.Exit(2)
