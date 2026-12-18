"""Orchestrate evaluation batches independently of presentation."""

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

from xeval.adapters.factory import create_adapter
from xeval.application.scheduler import schedule_trials
from xeval.application.types import AdapterFactory, ProgressCallback
from xeval.config.agent import ConnectionConfig
from xeval.config.errors import ConfigurationError
from xeval.domain.experiments import ExperimentIdentity
from xeval.domain.suites import SuiteDefinition
from xeval.domain.tasks import BatchOptions, LLMGrader, Task
from xeval.evaluation.aggregation import summarize_batch
from xeval.evaluation.experiments import experiment_manifest
from xeval.evaluation.model_client import EvaluationModel
from xeval.evaluation.template_engine import resolve_template
from xeval.runtime_logging import log_context
from xeval.storage.artifacts import create_batch_directory, write_json

logger = logging.getLogger(__name__)


async def run_batch(
    tasks: list[Task],
    options: BatchOptions,
    config: ConnectionConfig,
    output: Path,
    adapter_factory: AdapterFactory = create_adapter,
    on_progress: ProgressCallback | None = None,
    evaluation_model: EvaluationModel | None = None,
    *,
    experiment: ExperimentIdentity | None = None,
    suite: SuiteDefinition | None = None,
) -> dict:
    """Execute isolated Trials and persist one batch with bounded concurrency.

    A supplied Suite must declare exactly the provided Task IDs. Its definition
    and resolved content fingerprints are saved before connecting to the Agent.
    concurrency=1 preserves sequential ordering. Repetitions also consume worker
    slots. Cancellation stops queued work and cancels active sessions, retaining
    their evidence and partial summary. The adapter is shared across workers and
    must support concurrent independent sessions. The caller owns the optional EvaluationModel.
    Progress callbacks execute on the
    event loop, receive start(None)/finish(result), and must not raise or block.
    """
    identifiers = {task.id for task in tasks}
    if len(identifiers) != len(tasks):
        raise ConfigurationError("Task IDs must be unique within a batch")
    if suite is not None and identifiers != {member.id for member in suite.tasks}:
        raise ConfigurationError("Resolved Tasks do not match declared Suite membership")
    for task in tasks:
        for grader in task.graders:
            if isinstance(grader, LLMGrader):
                resolve_template(grader)
                if options.grade and evaluation_model is None:
                    raise ConfigurationError(
                        "LLM graders require an [evaluation_model] configuration section"
                    )
    started_at = datetime.now(UTC)
    started = monotonic()
    directory = create_batch_directory(output, started_at)
    batch_id = directory.name
    with log_context(batch_id=batch_id):
        logger.info(
            "Batch started tasks=%d repeat=%d concurrency=%d directory=%s",
            len(tasks),
            options.repeat,
            options.concurrency,
            directory,
        )
        manifest = experiment_manifest(
            tasks,
            config.snapshot(),
            experiment or ExperimentIdentity(),
            evaluation_model.snapshot() if evaluation_model else None,
            options.repeat,
            options.concurrency,
            suite=suite,
        )
        write_json(directory / "experiment.json", manifest.model_dump(mode="json"))
        if suite is not None:
            write_json(
                directory / "suite.json",
                {
                    "schema_version": 1,
                    "definition": suite.model_dump(mode="json"),
                    "task_fingerprints": manifest.task_fingerprints,
                },
            )
        adapter = adapter_factory(config)
        try:
            results = await schedule_trials(
                tasks,
                options,
                adapter,
                config,
                directory,
                on_progress,
                evaluation_model=evaluation_model,
            )
        finally:
            try:
                await asyncio.wait_for(adapter.aclose(), timeout=3)
            except (Exception, asyncio.CancelledError):
                logger.warning("Adapter cleanup failed", exc_info=True)
                # Cleanup failures must not discard persisted Trial results.
                pass
        summary = summarize_batch(
            batch_id,
            directory,
            tasks,
            results,
            options,
            started_at.isoformat(),
            datetime.now(UTC).isoformat(),
            monotonic() - started,
        )
        summary["experiment"] = manifest.model_dump(mode="json")
        write_json(directory / "summary.json", summary)
        logger.info(
            "Batch finished started=%d passed=%d duration=%.3fs directory=%s",
            len(results),
            summary["passed"],
            summary["duration"],
            summary["directory"],
        )
        return summary
