"""Assemble the public CLI and its offline resource groups."""

import typer

from xeval.cli.catalog import grader_app, task_app, validate
from xeval.cli.evaluation import regrade, run
from xeval.cli.model_eval import model_eval
from xeval.cli.regression import compare, gate
from xeval.cli.reports import report_app
from xeval.cli.suites import suite_app

app = typer.Typer(no_args_is_help=True)
app.add_typer(task_app, name="task")
app.add_typer(suite_app, name="suite")
app.add_typer(grader_app, name="grader")
app.add_typer(report_app, name="report")
app.command()(run)
app.command(name="model-eval")(model_eval)
app.command()(regrade)
app.command()(compare)
app.command()(gate)
app.command()(validate)


@app.callback()
def main() -> None:
    """Execute evaluations, inspect Suites and apply offline regression gates."""
