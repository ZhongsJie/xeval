"""Compose a persisted execution with an independent scoring attempt."""

from pathlib import Path

from xeval.adapters.base import AgentAdapter
from xeval.config.agent import ConnectionConfig
from xeval.domain.results import TrialResult
from xeval.domain.tasks import Task
from xeval.evaluation.assessment import assess_execution
from xeval.evaluation.model_client import EvaluationModel
from xeval.evaluation.policy import project_trial
from xeval.execution.lifecycle import capture_trial
from xeval.storage.artifacts import ArtifactStore


async def execute_trial(
    task: Task,
    iteration: int,
    adapter: AgentAdapter,
    config: ConnectionConfig,
    directory: Path,
    evaluation_model: EvaluationModel | None = None,
    *,
    grade: bool = True,
) -> TrialResult:
    """Capture, optionally score saved facts, and persist their projection."""
    execution = await capture_trial(task, iteration, adapter, config, directory)
    trial_directory = directory / execution.trial_id
    assessment = await assess_execution(
        trial_directory, evaluation_model, task=task, skip=not grade
    )
    result = project_trial(execution, assessment)
    ArtifactStore(trial_directory).save_result(result)
    return result
