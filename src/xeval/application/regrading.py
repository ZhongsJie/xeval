"""Create independent reports by scoring saved executions without an Agent."""

import os
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from uuid import uuid4

from xeval.application.queries import read_summary
from xeval.application.types import RegradeProgressCallback
from xeval.config.errors import ConfigurationError
from xeval.domain.experiments import ExperimentIdentity, ExperimentManifest
from xeval.domain.results import ExecutionRecord
from xeval.domain.tasks import BatchOptions, Task
from xeval.evaluation.aggregation import summarize_batch
from xeval.evaluation.assessment import assess_execution
from xeval.evaluation.experiments import experiment_manifest
from xeval.evaluation.model_client import EvaluationModel
from xeval.evaluation.policy import project_trial
from xeval.evaluation.reliability import batch_reliability
from xeval.storage.artifacts import ArtifactStore, read_json_object, trial_directory, write_json


def _sources(source: Path) -> tuple[list[Path], ExperimentManifest | None]:
    """Resolve one captured Trial or one explicitly selected batch summary."""
    if source.is_dir() and (source / "execution.json").is_file():
        path = source.parent / "experiment.json"
        manifest = (
            ExperimentManifest.model_validate(read_json_object(path)) if path.is_file() else None
        )
        return [source], manifest
    path = source / "summary.json" if source.is_dir() else source
    summary = read_summary(path)
    sources = []
    seen = set()
    for trial in summary["trials"]:
        directory = trial_directory(path.parent, trial).resolve()
        if directory in seen:
            raise ConfigurationError("Batch contains duplicate source executions")
        seen.add(directory)
        try:
            execution = ArtifactStore(directory).execution()
        except (OSError, ValueError) as error:
            raise ConfigurationError("Invalid or unreadable source execution") from error
        declared = {field: trial[field] for field in ExecutionRecord.model_fields}
        if execution.model_dump(mode="json") != declared:
            raise ConfigurationError("Batch Trial does not match its saved execution")
        sources.append(directory)
    return sources, ExperimentManifest.model_validate(summary["experiment"])


async def regrade(
    source: Path,
    *,
    tasks: list[Task] | None = None,
    evaluation_model: EvaluationModel | None = None,
    output: Path | None = None,
    on_progress: RegradeProgressCallback | None = None,
) -> dict:
    """Score a Trial or batch into a new report, leaving original conclusions intact.

    Replacement tasks must retain all non-grading fields. All selection and
    model prerequisites are validated before scoring. Assessments are appended
    to their source Trials; report projections live in a separate directory.
    Progress callbacks receive Task, one-based position, total, and None before
    scoring or the result after scoring. They must not raise or block.
    """
    sources, original_manifest = _sources(source)
    replacements = {task.id: task for task in tasks or []}
    stores = [ArtifactStore(path) for path in sources]
    try:
        captured = [store.task() for store in stores]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ConfigurationError("Invalid or unreadable captured Task") from error
    unknown = replacements.keys() - {task.id for task in captured}
    if unknown:
        raise ConfigurationError("Replacement tasks do not belong to the selected executions")
    selected = [replacements.get(task.id, task) for task in captured]
    for original, replacement in zip(captured, selected, strict=True):
        if original.model_dump(exclude={"graders"}) != replacement.model_dump(exclude={"graders"}):
            raise ConfigurationError("Regrade can replace graders only")
        if any(grader.type == "llm" for grader in replacement.graders) and evaluation_model is None:
            raise ConfigurationError("Model regrading requires an explicit scoring configuration")
    started_at, started = datetime.now(UTC), monotonic()
    identifier = "regrade-" + uuid4().hex
    root = output or (source if source.is_dir() else source.parent) / "regrades"
    directory = root / identifier
    directory.mkdir(parents=True, exist_ok=False)
    results = []
    for position, (path, task) in enumerate(zip(sources, selected, strict=True), start=1):
        execution = ArtifactStore(path).execution()
        if on_progress is not None:
            on_progress(task, position, len(sources), None)
        assessment = await assess_execution(path, evaluation_model, task=task)
        result = project_trial(execution, assessment)
        result.artifact_path = os.path.relpath(path.resolve(), directory.resolve())
        results.append(result)
        if on_progress is not None:
            on_progress(task, position, len(sources), result)
        if assessment.status == "cancelled":
            break
    unique_tasks = list({task.id: task for task in selected}.values())
    selected_counts = Counter(task.id for task in selected)
    repeat = max(selected_counts.values(), default=1)
    options = BatchOptions(repeat=repeat)
    summary = summarize_batch(
        identifier,
        directory,
        unique_tasks,
        results,
        options,
        started_at.isoformat(),
        datetime.now(UTC).isoformat(),
        monotonic() - started,
    )
    manifest = experiment_manifest(
        unique_tasks,
        {},
        original_manifest.identity if original_manifest else ExperimentIdentity(),
        evaluation_model.snapshot() if evaluation_model else None,
        repeat,
        original_manifest.concurrency if original_manifest else 1,
    )
    if original_manifest:
        manifest.connection_fingerprint = original_manifest.connection_fingerprint
        manifest.target_fingerprint = original_manifest.target_fingerprint
    summary["planned"] = len(sources)
    for definition in summary["tasks"]:
        definition["planned_trials"] = selected_counts[definition["id"]]
    summary["task_reliability"] = batch_reliability(summary["trials"], summary["tasks"])
    summary["experiment"] = manifest.model_dump(mode="json")
    summary["operation"] = "regrade"
    summary["source"] = os.path.relpath(source.resolve(), directory.resolve())
    write_json(directory / "experiment.json", manifest.model_dump(mode="json"))
    write_json(directory / "summary.json", summary)
    return summary
