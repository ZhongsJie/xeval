"""Start the fixed report frontend or query saved report metadata offline."""

import webbrowser
from pathlib import Path

import typer

from xeval.application.queries import ModelEvalReportQuery, ReportQuery, read_summary
from xeval.cli.presentation import print_data, print_rows
from xeval.config.runtime import ReportSettings, load_report_settings
from xeval.viewer.server import ReportServer

report_app = typer.Typer(
    invoke_without_command=True, help="Browse saved results in a local frontend."
)


@report_app.callback()
def report(
    context: typer.Context,
    source: Path = typer.Option(Path(".xeval"), help="Saved results directory."),
    config: Path = typer.Option(Path("xeval.toml"), help="TOML configuration file."),
    port: int = typer.Option(8000, min=1, max=65535, help="Loopback HTTP port."),
    model_eval: Path | None = typer.Option(
        None, "--model-eval", dir_okay=False, help="Open a saved model evaluation JSON report."
    ),
    open_report: bool = typer.Option(True, "--open/--no-open", "-o", help="Open the browser."),
) -> None:
    """Start the packaged read-only frontend for a saved-results source."""
    if context.invoked_subcommand is not None:
        return
    try:
        settings = load_report_settings(config) if config.exists() else ReportSettings()
        model_report = ModelEvalReportQuery(model_eval) if model_eval is not None else None
        with ReportServer(
            source, port, settings=settings, model_eval_report=model_report
        ) as server:
            url = server.url
            if model_eval is not None:
                url += "/#workspace=model-evals&model_report=%40selected"
            typer.echo(f"Report frontend: {url}")
            typer.echo(f"Source: {server.query.root}")
            typer.echo("Press Ctrl+C to stop.")
            if open_report:
                try:
                    opened = webbrowser.open(url)
                except (OSError, webbrowser.Error):
                    opened = False
                if not opened:
                    typer.echo("Browser could not be opened; use the report URL.", err=True)
            server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        typer.echo("Report server stopped.")
    except (OSError, ValueError) as error:
        typer.echo(
            f"Report server failed ({type(error).__name__}). Check the report path and --port.",
            err=True,
        )
        raise typer.Exit(2) from error


@report_app.command("list")
def list_reports(
    source: Path = typer.Argument(Path(".xeval")),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """List saved batches without starting a server or modifying files."""
    try:
        if not source.exists():
            raise FileNotFoundError()
        result = ReportQuery(source).reports()
    except (OSError, ValueError) as error:
        typer.echo(f"Report query failed ({type(error).__name__})", err=True)
        raise typer.Exit(2) from error
    if json_output:
        print_data(result, True)
    else:
        print_rows(
            result["reports"],
            [
                ("source_relative_path", "Batch"),
                ("operation", "Operation"),
                ("started_at", "Started"),
                ("planned", "Planned"),
                ("started", "Executed"),
                ("pass_rate", "Pass rate"),
            ],
        )
    for warning in result["warnings"]:
        typer.echo(f"Skipped {warning['source_relative_path']} ({warning['error']})", err=True)
    if result["warnings"]:
        raise typer.Exit(1)


@report_app.command("show")
def show_report(source: Path, json_output: bool = typer.Option(False, "--json")) -> None:
    """Inspect a saved batch; failed evaluations still count as successful reads."""
    try:
        value = read_summary(source)
    except (OSError, ValueError, TypeError, KeyError) as error:
        typer.echo(f"Report query failed ({type(error).__name__})", err=True)
        raise typer.Exit(2) from error
    print_data(value, json_output)
