"""Run evaluations, independent regrading and comparability checks."""

import asyncio
import logging
from pathlib import Path

import typer
from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)

from xeval.application.regrading import regrade as regrade_saved
from xeval.application.service import run_evaluation
from xeval.cli.model_eval import identify_model_evals, run_model_eval_batch
from xeval.cli.presentation import emit_summary
from xeval.config.errors import ConfigurationError
from xeval.config.loading import load_tasks
from xeval.config.runtime import load_config, load_evaluation_model_config
from xeval.config.suites import load_suite
from xeval.domain.results import TrialResult
from xeval.domain.tasks import BatchOptions, LLMGrader, Task, select_tasks
from xeval.evaluation.model_client import ChatCompletionsEvaluator
from xeval.runtime_logging import evaluation_logging

logger = logging.getLogger(__name__)


def run(
    task_source: Path | None = typer.Option(
        None,
        "--task",
        metavar="PATH",
        help="Task file, package or directory; mutually exclusive with --suite.",
    ),
    suite_source: Path | None = typer.Option(
        None, "--suite", metavar="FILE", help="Suite YAML file; mutually exclusive with --task."
    ),
    dataset: Path | None = typer.Option(
        None,
        dir_okay=False,
        help="Model evaluation dataset, defaults to dataset.yaml beside the task.",
    ),
    excel: Path | None = typer.Option(
        None, dir_okay=False, help="Write a model evaluation workbook to this file."
    ),
    grade: bool = typer.Option(
        True, "--grade/--no-grade", help="Score captured evidence; disable to defer grading."
    ),
    debug: bool = typer.Option(False, "--debug", help="Log model request and response bodies."),
    repeat: int = typer.Option(1, min=1),
    concurrency: int = typer.Option(1, min=1, help="Maximum simultaneous Trials."),
    config: Path = typer.Option(
        Path("xeval.toml"), help="Unified Agent and Evaluation model TOML configuration."
    ),
    output: Path = Path(".xeval"),
    json_output: bool = typer.Option(False, "--json", help="Print machine-readable JSON."),
    tags: list[str] | None = typer.Option(
        None, "--tag", help="Filter --task by exact tag; repeat to require all tags."
    ),
) -> None:
    """Execute one mutually exclusive --task or --suite source.

    Dispatch model evaluation tasks by kind. Agent task sources support --tag
    selection; Suite membership is fixed. Source
    option conflicts are rejected before loading files or creating run logs.
    """
    source = task_source if task_source is not None else suite_source
    if source is None or (task_source is not None and suite_source is not None):
        raise typer.BadParameter("Specify exactly one of --task or --suite.")
    if suite_source is not None and tags:
        raise typer.BadParameter("Suite membership is fixed; --tag is not supported with --suite.")
    try:
        models = identify_model_evals(source) if suite_source is None else []
        if models:
            if tags or not grade or debug:
                raise typer.BadParameter("--tag, --no-grade and --debug apply to Agent tasks.")
            with evaluation_logging(output):
                run_model_eval_batch(
                    source,
                    models,
                    dataset=dataset,
                    repeat=repeat,
                    concurrency=concurrency,
                    output=output,
                    excel=excel,
                    json_output=json_output,
                )
            return
        if dataset is not None or excel is not None:
            raise typer.BadParameter("--dataset and --excel require a model evaluation task.")
        with evaluation_logging(output, debug=debug):
            logger.info("Loading tasks")
            if suite_source is not None:
                suite, loaded_tasks = load_suite(source)
            else:
                suite = None
                loaded_tasks = load_tasks(source)
            tasks = select_tasks(loaded_tasks, tags or ())
            if not tasks:
                raise ConfigurationError("No tasks match the selected tags")
            logger.info("Tasks loaded count=%d", len(tasks))
            logger.info("Loading runtime configuration")
            runtime_settings = load_config(config)
            logger.info("Runtime configuration loaded")
            evaluation_model_config = runtime_settings.evaluation_model
            for task in tasks:
                for grader in task.graders:
                    if grade and isinstance(grader, LLMGrader) and evaluation_model_config is None:
                        raise ConfigurationError(
                            "LLM graders require a [evaluation_model] section "
                            "in the TOML configuration"
                        )
            options = BatchOptions(repeat=repeat, concurrency=concurrency, grade=grade)
            console = Console(stderr=True)
            with Progress(
                SpinnerColumn(),
                TextColumn("{task.description}", markup=False),
                BarColumn(),
                MofNCompleteColumn(),
                TimeElapsedColumn(),
                TimeRemainingColumn(),
                console=console,
                disable=not console.is_terminal,
            ) as progress:
                progress_id = progress.add_task("Starting evaluation", total=len(tasks) * repeat)

                active: set[tuple[str, int]] = set()

                def update_progress(task: Task, iteration: int, result: TrialResult | None) -> None:
                    """Refresh the active task and advance after persisting its result."""
                    key = (task.id, iteration)
                    if result is None:
                        active.add(key)
                    else:
                        active.discard(key)
                    task_label = task.name or task.id
                    description = (
                        f"{task_label} · Trial {iteration}/{repeat}"
                        if concurrency == 1
                        else f"Running {len(active)}/{concurrency} · {task_label} #{iteration}"
                    )
                    progress.update(
                        progress_id,
                        description=description,
                        advance=0 if result is None else 1,
                    )

                async def execute_with_evaluation_model() -> dict:
                    """Own the optional Evaluation model client across all workers in this batch."""
                    evaluation_model_client = (
                        ChatCompletionsEvaluator(evaluation_model_config)
                        if grade and evaluation_model_config
                        else None
                    )
                    try:
                        return await run_evaluation(
                            tasks,
                            options,
                            runtime_settings.agent,
                            output,
                            on_progress=update_progress,
                            evaluation_model=evaluation_model_client,
                            experiment=runtime_settings.experiment,
                            suite=suite,
                        )
                    finally:
                        if evaluation_model_client:
                            await evaluation_model_client.aclose()

                summary = asyncio.run(execute_with_evaluation_model())
    except ConfigurationError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    except (OSError, ValueError) as exc:
        typer.echo(f"Execution setup failed ({type(exc).__name__})", err=True)
        raise typer.Exit(2) from exc
    emit_summary(summary, json_output)


def regrade(
    source: Path,
    tasks: Path | None = typer.Option(
        None, help="Replacement Task definitions; only graders may change."
    ),
    config: Path = typer.Option(
        Path("xeval.toml"), help="Scoring-model TOML, relative to the current directory."
    ),
    output: Path | None = typer.Option(
        None, help="Root directory for independent regrade reports."
    ),
    json_output: bool = typer.Option(False, "--json", help="Print a machine-readable summary."),
) -> None:
    """Score saved Trial/batch evidence without sending inputs to an Agent."""
    try:
        replacements = load_tasks(tasks) if tasks else None
        settings = load_evaluation_model_config(config)

        console = Console(stderr=True)
        with Progress(
            SpinnerColumn(),
            TextColumn("{task.description}", markup=False),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            TimeRemainingColumn(),
            console=console,
            disable=not console.is_terminal,
        ) as progress:
            progress_id = progress.add_task("Starting regrade", total=None)

            def update_progress(
                task: Task, position: int, total: int, result: TrialResult | None
            ) -> None:
                """Show the active saved Trial and advance after its assessment."""
                progress.update(
                    progress_id,
                    total=total,
                    completed=position - 1 if result is None else position,
                    description=f"{task.name or task.id} · Trial {position}/{total}",
                )

            async def execute() -> dict:
                """Own the scoring client throughout regrading and cleanup."""
                model = ChatCompletionsEvaluator(settings) if settings else None
                try:
                    return await regrade_saved(
                        source,
                        tasks=replacements,
                        evaluation_model=model,
                        output=output,
                        on_progress=update_progress,
                    )
                finally:
                    if model:
                        await model.aclose()

            summary = asyncio.run(execute())
    except (ConfigurationError, OSError, ValueError) as error:
        typer.echo(f"Regrade failed: {error}", err=True)
        raise typer.Exit(2) from error
    emit_summary(summary, json_output)
