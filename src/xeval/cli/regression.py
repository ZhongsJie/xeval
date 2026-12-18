"""Expose saved-result comparisons and quality gates for local and CI use."""

from pathlib import Path

import typer

from xeval.application.comparison import load_batch, load_gate_policy, save_report
from xeval.cli.presentation import print_data, print_rows
from xeval.config.errors import ConfigurationError
from xeval.evaluation.regression import compare_results, evaluate_gate


def compare(
    baseline: Path,
    candidate: Path,
    variable: str | None = typer.Option(
        None, help="Intentional change: target_version or tools_version."
    ),
    json_output: bool = typer.Option(False, "--json", help="Print a machine-readable comparison."),
    output: Path | None = typer.Option(
        None, help="Save JSON outside the source batch directories."
    ),
) -> None:
    """Check comparability and report per-Task quality and resource changes."""
    try:
        result = compare_results(load_batch(baseline), load_batch(candidate), variable)
        save_report(output, result.model_dump(mode="json"), [baseline, candidate])
    except (ConfigurationError, OSError, ValueError) as error:
        typer.echo(f"Comparison failed: {error}", err=True)
        raise typer.Exit(2) from error
    if json_output:
        print_data(result.model_dump(mode="json"), True)
    else:
        typer.echo(f"Comparability: {result.status}")
        typer.echo(f"Observed quality: {result.quality_status}")
        if result.differences:
            typer.echo("Different controls: " + ", ".join(result.differences))
        if result.unknown:
            typer.echo("Unknown controls: " + ", ".join(result.unknown))
        print_rows(
            [
                {
                    "task": row.task_id,
                    "change": row.change,
                    "baseline": row.baseline.pass_rate if row.baseline else None,
                    "candidate": row.candidate.pass_rate if row.candidate else None,
                    "delta": row.delta.get("pass_rate"),
                }
                for row in result.tasks
            ],
            [
                ("task", "Task"),
                ("change", "Change"),
                ("baseline", "Baseline pass rate"),
                ("candidate", "Candidate pass rate"),
                ("delta", "Delta"),
            ],
        )
    # Preserve compare's existing exit contract: quality thresholds belong to gate.
    if result.status != "comparable":
        raise typer.Exit(1)


def gate(
    baseline: Path,
    candidate: Path,
    policy: Path = typer.Option(..., help="Declarative gate policy YAML."),
    variable: str | None = typer.Option(
        None, help="Intentional change: target_version or tools_version."
    ),
    json_output: bool = typer.Option(False, "--json", help="Print a machine-readable gate report."),
    output: Path | None = typer.Option(
        None, help="Save JSON outside the source batch directories."
    ),
) -> None:
    """Evaluate comparable independent runs against explicit regression thresholds."""
    try:
        settings = load_gate_policy(policy)
        result = evaluate_gate(load_batch(baseline), load_batch(candidate), settings, variable)
        save_report(output, result.model_dump(mode="json"), [baseline, candidate, policy])
    except (ConfigurationError, OSError, ValueError) as error:
        typer.echo(f"Gate failed: {error}", err=True)
        raise typer.Exit(2) from error
    if json_output:
        print_data(result.model_dump(mode="json"), True)
    else:
        typer.echo(f"Gate: {result.status}")
        print_rows(
            [check.model_dump() for check in result.checks],
            [
                ("name", "Check"),
                ("status", "Status"),
                ("actual", "Actual"),
                ("limit", "Limit"),
                ("reason", "Reason"),
            ],
        )
    if result.status != "passed":
        raise typer.Exit(1)
