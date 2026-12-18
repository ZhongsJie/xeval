"""Expose evaluation execution independently of any report frontend."""

from pathlib import Path

from xeval.adapters.factory import create_adapter
from xeval.application.batch import run_batch
from xeval.application.types import AdapterFactory, ProgressCallback
from xeval.config.agent import ConnectionConfig
from xeval.domain.experiments import ExperimentIdentity
from xeval.domain.suites import SuiteDefinition
from xeval.domain.tasks import BatchOptions, Task
from xeval.evaluation.model_client import EvaluationModel


async def run_evaluation(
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
    """Run and persist a batch without acquiring presentation resources."""
    return await run_batch(
        tasks,
        options,
        config,
        output,
        adapter_factory,
        on_progress,
        evaluation_model,
        experiment=experiment,
        suite=suite,
    )
