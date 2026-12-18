"""Expose direct model API tests and machine-readable reports."""

import asyncio
import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import NoReturn

import httpx
import typer
import yaml
from pydantic import ValidationError
from rich.cells import cell_len, chop_cells
from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)

from xeval.application.model_eval import (
    ModelEvalDataset,
    ModelEvalReport,
    ModelEvalTask,
    ModelEvalTrial,
    run_model_eval,
)
from xeval.application.model_eval_dataset import load_model_eval_dataset
from xeval.application.model_eval_report import export_model_eval_excel
from xeval.config.loading import discover_task_files, find_task_manifest
from xeval.runtime_logging import log_context
from xeval.storage.artifacts import create_batch_directory, write_json

logger = logging.getLogger(__name__)


def model_eval(
    task: Path = typer.Option(..., "--task", dir_okay=False),
    dataset: Path = typer.Option(..., "--dataset", dir_okay=False),
    api_key_env: str | None = typer.Option(None, help="Override the API key environment variable."),
    anthropic_version: str = typer.Option("2023-06-01"),
    repeat: int = typer.Option(1, min=1),
    concurrency: int = typer.Option(1, min=1),
    timeout: float = typer.Option(60, min=0.01),
    excel: Path | None = typer.Option(
        None, "--excel", dir_okay=False, help="Write an Excel workbook with evaluation statistics."
    ),
    output: Path | None = typer.Option(
        None, dir_okay=False, help="Write a JSON report to this file."
    ),
) -> None:
    """Run a model test task and exit with 1 if any trial fails or errors."""
    try:
        definition = ModelEvalTask.model_validate(yaml.safe_load(task.read_text(encoding="utf-8")))
    except (OSError, ValueError, yaml.YAMLError):
        _configuration_error("Invalid model evaluation task")
    if excel is not None and output is not None and excel.resolve() == output.resolve():
        _configuration_error("JSON and Excel report paths must differ")
    cases = _load_model_eval_dataset(dataset)
    with _model_eval_progress() as progress:
        progress_id = progress.add_task(
            "Starting model evaluation", total=len(cases.inputs) * repeat
        )
        report = _execute_model_eval(
            definition,
            task,
            cases,
            progress=progress,
            progress_id=progress_id,
            repeat=repeat,
            concurrency=concurrency,
            timeout=timeout,
            api_key_env=api_key_env,
            anthropic_version=anthropic_version,
        )
    _write_model_eval(report, output=output, excel=excel)


def identify_model_evals(source: Path) -> list[tuple[Path, ModelEvalTask]]:
    """Detect one or more model task manifests without changing Agent discovery."""
    if source.is_dir():
        manifest = find_task_manifest(source)
        manifests = [manifest] if manifest is not None else discover_task_files(source)
    else:
        manifests = [source]
    models = []
    for manifest in manifests:
        try:
            data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError, yaml.YAMLError):
            continue
        if isinstance(data, dict) and data.get("kind") == "model-eval":
            try:
                models.append((manifest, ModelEvalTask.model_validate(data)))
            except ValueError:
                _configuration_error("Invalid model evaluation task")
    if models and len(models) != len(manifests):
        _configuration_error("Model and Agent tasks must run in separate batches")
    if len({task.id for _, task in models}) != len(models):
        _configuration_error("Model evaluation task IDs must be unique within a batch")
    return models


def run_model_eval_batch(
    source: Path,
    tasks: list[tuple[Path, ModelEvalTask]],
    *,
    dataset: Path | None,
    repeat: int,
    concurrency: int,
    output: Path,
    excel: Path | None,
    json_output: bool,
) -> None:
    """Execute a model task from run and save an independent batch report."""
    started_at = datetime.now(UTC)
    started = monotonic()
    logger.info(
        "Model evaluation started tasks=%d repeat=%d concurrency=%d",
        len(tasks),
        repeat,
        concurrency,
    )
    task_cases = [
        (
            manifest,
            task,
            _load_model_eval_dataset(
                dataset if dataset is not None else manifest.with_name("dataset.yaml")
            ),
        )
        for manifest, task in tasks
    ]
    total = sum(len(cases.inputs) for _, _, cases in task_cases) * repeat
    with _model_eval_progress() as progress:
        progress_id = progress.add_task("Starting model evaluation", total=total)
        reports = [
            _execute_model_eval(
                task,
                manifest,
                cases,
                progress=progress,
                progress_id=progress_id,
                repeat=repeat,
                concurrency=concurrency,
            )
            for manifest, task, cases in task_cases
        ]
    report = reports[0]
    if len(reports) > 1:
        report = ModelEvalReport(
            started_at=started_at,
            duration_seconds=monotonic() - started,
            task_id=source.name,
            dataset_id=report.dataset_id
            if all(item.dataset_id == report.dataset_id for item in reports)
            else "Multiple datasets",
            output_type=report.output_type
            if all(item.output_type == report.output_type for item in reports)
            else "mixed",
            check=report.check,
            repeat=repeat,
            concurrency=concurrency,
            counts={
                status: sum(item.counts[status] for item in reports) for status in report.counts
            },
            input_records=[record for item in reports for record in item.input_records],
            trials=[trial for item in reports for trial in item.trials],
        )
    directory = create_batch_directory(output, report.started_at or datetime.now(UTC))
    with log_context(batch_id=directory.name):
        logger.info("Model evaluation finished directory=%s counts=%s", directory, report.counts)
        _write_model_eval(
            report, output=directory / "report.json", excel=excel, json_output=json_output
        )


def _load_model_eval_dataset(path: Path) -> ModelEvalDataset:
    """Load and validate a model evaluation dataset."""
    try:
        return load_model_eval_dataset(path)
    except (ValidationError, OSError, UnicodeError, yaml.YAMLError):
        _configuration_error(f"Invalid model test dataset: {path}")
    except ValueError as error:
        _configuration_error(f"Invalid model test dataset: {error}")


def _model_eval_progress() -> Progress:
    """Create a terminal-only progress bar on stderr."""
    console = Console(stderr=True)
    return Progress(
        SpinnerColumn(),
        TextColumn("{task.description}", markup=False),
        BarColumn(),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        TimeRemainingColumn(),
        console=console,
        disable=not console.is_terminal,
    )


def _progress_input_preview(trial: ModelEvalTrial, max_width: int = 48) -> str:
    """Return a single-line, display-width-bounded preview of a trial input."""
    text = (
        " ".join((trial.input_text or "").split())
        or " ".join((trial.input_label or "").split())
        or trial.input_id
    )
    if cell_len(text) <= max_width:
        return text
    return chop_cells(text, max_width - 1)[0].rstrip() + "\u2026"


def _execute_model_eval(
    definition: ModelEvalTask,
    manifest: Path,
    cases: ModelEvalDataset,
    *,
    progress: Progress,
    progress_id: TaskID,
    repeat: int,
    concurrency: int,
    timeout: float = 60,
    api_key_env: str | None = None,
    anthropic_version: str = "2023-06-01",
) -> ModelEvalReport:
    """Run one model task and advance the shared bar as each trial finishes."""
    progress.update(progress_id, description=definition.id)

    def update_progress(trial: ModelEvalTrial) -> None:
        """Display the last completed trial and advance the batch count."""
        preview = _progress_input_preview(trial)
        progress.update(
            progress_id,
            description=f"{definition.id} · {preview} · Trial {trial.attempt}/{repeat}",
            advance=1,
        )

    messages_api = definition.output.type == "messages"
    default_key_env = "ANTHROPIC_API_KEY" if messages_api else "OPENAI_API_KEY"
    api_key = os.environ.get(api_key_env or default_key_env)
    if api_key_env and not api_key:
        _configuration_error("The requested API key environment variable is empty")
    headers = {"anthropic-version": anthropic_version} if messages_api else {}
    if api_key:
        if messages_api:
            headers["x-api-key"] = api_key
        else:
            headers["authorization"] = f"Bearer {api_key}"

    async def execute() -> ModelEvalReport:
        """Own the HTTP client for the duration of the batch."""
        async with httpx.AsyncClient(headers=headers, timeout=timeout) as client:
            return await run_model_eval(
                definition,
                cases,
                client,
                task_directory=manifest.parent,
                repeat=repeat,
                concurrency=concurrency,
                on_trial_complete=update_progress,
            )

    try:
        return asyncio.run(execute())
    except ValueError as error:
        _configuration_error(str(error))


def _write_model_eval(
    report: ModelEvalReport,
    *,
    output: Path | None,
    excel: Path | None,
    json_output: bool = False,
) -> None:
    """Persist or print model evaluation results and set the trial-based exit status."""
    if output is not None:
        try:
            write_json(output, report.model_dump(mode="json"))
        except OSError:
            _configuration_error("Unable to write the model test report")
        typer.echo(f"Model evaluation report written to {output}", err=json_output)
    if output is None or json_output:
        typer.echo(report.model_dump_json(indent=2))
    if excel is not None:
        try:
            excel.write_bytes(export_model_eval_excel(report))
        except OSError:
            _configuration_error("Unable to write the model evaluation workbook")
        typer.echo(f"Excel report written to {excel}", err=True)
    if report.counts["failed"] or report.counts["error"]:
        raise typer.Exit(1)


def _configuration_error(message: str) -> NoReturn:
    """Print a CLI configuration error and terminate with status 2."""
    typer.echo(message, err=True)
    raise typer.Exit(2)
