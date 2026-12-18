"""Define validated inputs and structured results for offline regression decisions."""

from math import isfinite
from typing import Annotated, Literal

from pydantic import Field, model_validator

from xeval.domain.base import DisplayName, StrictModel
from xeval.domain.experiments import Comparability, ExperimentManifest
from xeval.domain.results import TrialResult
from xeval.domain.tasks import TaskTags

Rate = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Growth = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class TaskPlanSnapshot(StrictModel):
    """The declared sample denominator for one Task in a saved batch."""

    id: str
    name: str | None = None
    planned_trials: int = Field(ge=1)


class BatchSnapshot(StrictModel):
    """The validated comparison view extracted from a validated saved summary."""

    batch_id: str
    operation: Literal["run", "regrade"]
    planned: int = Field(ge=0)
    started: int = Field(ge=0)
    passed: int = Field(ge=0)
    duration: float = Field(ge=0, allow_inf_nan=False)
    tasks: list[TaskPlanSnapshot]
    trials: list[TrialResult]
    experiment: ExperimentManifest

    @model_validator(mode="after")
    def validate_membership(self) -> "BatchSnapshot":
        """Reject duplicated identities, inconsistent counts and undeclared Trials."""
        plans = {task.id: task.planned_trials for task in self.tasks}
        if len(plans) != len(self.tasks) or sum(plans.values()) != self.planned:
            raise ValueError("Invalid batch summary: inconsistent Task plans")
        if set(plans) != set(self.experiment.task_fingerprints):
            raise ValueError("Invalid batch summary: experiment Task membership differs")
        if self.operation == "run" and any(
            count != self.experiment.repeat for count in plans.values()
        ):
            raise ValueError("Invalid batch summary: Task sample counts differ from repeat")
        if self.experiment.suite is not None:
            if {member.id for member in self.experiment.suite.tasks} != set(plans):
                raise ValueError("Invalid batch summary: Suite membership differs")
        if len(self.trials) != self.started:
            raise ValueError("Invalid batch summary: started count differs")
        identifiers, iterations = set(), set()
        counts = dict.fromkeys(plans, 0)
        fingerprints: dict[str, tuple[str, str, str]] = {}
        for trial in self.trials:
            if (
                not isfinite(trial.duration)
                or trial.policy_version != self.experiment.policy_version
            ):
                raise ValueError("Invalid batch summary: invalid duration or policy version")
            key = (trial.task_id, trial.iteration)
            if trial.trial_id in identifiers or key in iterations or trial.task_id not in plans:
                raise ValueError("Invalid batch summary: duplicate or undeclared Trial")
            identifiers.add(trial.trial_id)
            iterations.add(key)
            counts[trial.task_id] += 1
            if counts[trial.task_id] > plans[trial.task_id]:
                raise ValueError("Invalid batch summary: more Trials than planned")
            if self.operation == "run" and trial.iteration > plans[trial.task_id]:
                raise ValueError("Invalid batch summary: Trial iteration exceeds plan")
            fingerprint = (trial.task_fingerprint, trial.grader_fingerprint, trial.policy_version)
            if fingerprints.setdefault(trial.task_id, fingerprint) != fingerprint:
                raise ValueError("Invalid batch summary: mixed Task or grading fingerprints")
        return self


class TaskMetrics(StrictModel):
    """Report all started samples, inconclusive results and complete usage coverage.

    Pass rate uses started samples. Unknown rate uses planned samples and includes
    unstarted or inconclusive Trials. Mean usage is null unless every started
    sample reports it; zero is retained when explicitly known.
    """

    planned: int
    started: int
    passed: int
    failed: int
    unknown: int
    pass_rate: float | None
    unknown_rate: float | None
    execution: dict[str, int]
    assessment: dict[str, int]
    evaluation: dict[str, int]
    mean_duration: float | None
    mean_agent_tokens: float | None
    mean_model_tokens: float | None
    agent_token_coverage: int
    model_token_coverage: int
    scores: dict[str, float | None]
    score_coverage: dict[str, int]


class TaskComparison(StrictModel):
    """Pair a Task's independent samples without pairing arbitrary Trial IDs."""

    task_id: str
    name: str | None = None
    change: Literal[
        "regressed",
        "recovered",
        "unchanged",
        "inconclusive",
        "definition_changed",
        "added",
        "removed",
    ]
    baseline: TaskMetrics | None
    candidate: TaskMetrics | None
    delta: dict[str, float | None] = Field(default_factory=dict)
    score_delta: dict[str, float | None] = Field(default_factory=dict)


class RegressionReport(Comparability):
    """Extend comparability with descriptive changes and qualified quality status."""

    schema_version: Literal[1] = 1
    baseline_batch: str
    candidate_batch: str
    quality_status: Literal[
        "regressed", "improved", "mixed", "unchanged", "insufficient_evidence", "not_comparable"
    ]
    tasks: list[TaskComparison]
    experiments: dict[str, ExperimentManifest]
    aggregate: dict[str, TaskMetrics]
    macro_pass_rate: dict[str, float | None]


class GatePolicy(StrictModel):
    """Explicit quality thresholds for comparable, fully executed run batches."""

    schema_version: Literal[1]
    min_pass_rate: Rate = 1.0
    max_unknown_rate: Rate = 0.0
    max_regressed_tasks: int = Field(default=0, ge=0)
    min_trials_per_task: int = Field(default=1, ge=1)
    critical_tasks: TaskTags = Field(default_factory=list)
    max_mean_duration_increase_ratio: Growth | None = None
    max_mean_agent_tokens_increase_ratio: Growth | None = None
    max_mean_model_tokens_increase_ratio: Growth | None = None


class GateCheck(StrictModel):
    """An auditable threshold or evidence prerequisite and its observed result."""

    name: DisplayName
    status: Literal["passed", "failed", "insufficient_evidence", "not_comparable"]
    reason: str
    actual: float | int | None = None
    limit: float | int | None = None


class GateReport(StrictModel):
    """A reproducible decision retaining its policy, checks and comparison inputs."""

    schema_version: Literal[1] = 1
    status: Literal["passed", "failed", "insufficient_evidence", "not_comparable"]
    policy: GatePolicy
    checks: list[GateCheck]
    comparison: RegressionReport
