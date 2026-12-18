"""Present evaluation summaries and machine-readable query responses."""

import json
import shlex

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text

from xeval.application.queries import report_source


def print_summary(summary: dict) -> None:
    """Print a concise batch verdict and its persisted artifact location.

    Dynamic task IDs and error messages are printed as plain text. The full JSON
    and original evidence remain in the batch directory for later inspection.
    """
    console = Console()
    rate = summary["pass_rate"]
    percent = "N/A" if rate is None else f"{rate:.0%}"
    console.print("\nEvaluation finished", style="bold")
    console.print(
        f"{summary['started']}/{summary['planned']} trials executed · "
        f"{summary['passed']} passed · Pass rate: {percent}"
    )
    table = Table("Task", "Trial", "Execution", "Assessment", "Evaluation", "Duration", "Tokens")
    for trial in summary["trials"]:
        table.add_row(
            Text(trial.get("task_name") or trial["task_id"]),
            str(trial["iteration"]),
            trial["execution_status"],
            trial["assessment_status"],
            trial["evaluation_status"],
            f"{trial['duration']:.2f}s",
            str(
                (trial.get("token_usage") or {}).get("total_tokens")
                if (trial.get("token_usage") or {}).get("total_tokens") is not None
                else "Unknown"
            ),
        )
    console.print(table)
    for trial in summary["trials"]:
        if trial.get("error"):
            console.print(Text(f"{trial['task_id']}: {trial['error']}", style="red"))
        for grade in trial.get("grades", []):
            if grade.get("grader_type") == "llm" and grade.get("error"):
                console.print(
                    Text(f"{trial['task_id']}/{grade['grader_id']}: {grade['error']}", style="red")
                )
    if summary["execution"].get("error"):
        console.print(
            "Connection errors: check the service URL and token. If using an HTTP proxy, "
            "add the service host to NO_PROXY and no_proxy."
        )
    console.print(Text(f"Batch: {summary['batch_id']}"))
    console.print(Text(f"Full results: {summary['directory']}/summary.json"))
    root = shlex.quote(str(report_source(summary)))
    console.print(Text(f"View results: xeval report --source {root}"))


def emit_summary(summary: dict, json_output: bool) -> None:
    """Print a batch and apply shared execution, assessment and verdict exits."""
    if json_output:
        typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print_summary(summary)
    if any(
        trial["execution_status"] == "cancelled" or trial["assessment_status"] == "cancelled"
        for trial in summary["trials"]
    ):
        raise typer.Exit(130)
    if any(
        trial["execution_status"] != "completed"
        or trial["assessment_status"] not in {"completed", "skipped"}
        or trial["evaluation_status"] in {"failed", "indeterminate"}
        for trial in summary["trials"]
    ):
        raise typer.Exit(1)


def print_data(value: dict, json_output: bool) -> None:
    """Write pure JSON or plain, untruncated structured details without markup."""
    text = json.dumps(value, ensure_ascii=False, indent=2)
    if json_output:
        typer.echo(text)
    else:
        Console().print(Text(text))


def print_rows(rows: list[dict], columns: list[tuple[str, str]]) -> None:
    """Render parallel catalog fields as text, preserving untrusted names."""
    table = Table()
    for _, label in columns:
        table.add_column(label, overflow="fold")
    for row in rows:
        table.add_row(
            *(
                Text(str(row.get(key) if row.get(key) is not None else "Unknown"))
                for key, _ in columns
            )
        )
    Console().print(table)
