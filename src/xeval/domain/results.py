"""Define results contracts without transport or presentation dependencies."""

from typing import Literal

from pydantic import Field, JsonValue

from xeval.domain.base import DisplayName, StrictModel
from xeval.domain.events import TokenUsage
from xeval.domain.tasks import StopTrigger

ExecutionStatus = Literal["completed", "error", "blocked", "cancelled"]
AssessmentStatus = Literal["completed", "cancelled", "error", "skipped"]
EvaluationStatus = Literal["passed", "failed", "indeterminate", "not_evaluated"]


class AssertionResult(StrictModel):
    """A static verdict and the evidence used to reach it."""

    name: DisplayName | None = None
    status: Literal["passed", "failed", "indeterminate"]
    reason: str
    evidence_ids: list[str] = Field(default_factory=list)


class Grade(StrictModel):
    """One grader's verdict with individual assertion results and evidence links."""

    grader_id: str
    grader_type: Literal["code", "llm"] = "code"
    grader_version: str = "1"
    score: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    threshold: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    reason: str | None = None
    error: str | None = None
    issue: Literal["insufficient_evidence", "grader_error", "cancelled"] | None = None
    model: str | None = None
    duration: float = Field(default=0, ge=0)
    evaluation_model_usage: TokenUsage | None = None
    evaluator: str | None = None
    template: dict[str, JsonValue] | None = None
    status: Literal["passed", "failed", "indeterminate"]
    assertions: list[AssertionResult] = Field(default_factory=list)


class Outcome(StrictModel):
    """Final environment state, unknown unless independently observed.

    Current protocol adapters do not inspect final business state. Transcript
    statements and tool invocations alone cannot establish an observed outcome.
    """

    status: Literal["unknown", "observed"] = "unknown"
    state: JsonValue = None


class TurnResult(StrictModel):
    """One attempted turn, including its deadline and observed terminal status."""

    turn_index: int = Field(ge=1)
    prompt: str
    timeout: float = Field(gt=0, allow_inf_nan=False)
    execution_status: ExecutionStatus
    terminal_observed: bool = False
    error: str | None = None
    started_at: str
    finished_at: str
    duration: float = Field(ge=0)


class ExecutionRecord(StrictModel):
    """Persist execution facts independently of all scoring attempts.

    Completed execution requires every configured turn's successful Agent end or
    an accepted configured event stop. termination_reason distinguishes
    these endpoints; neither establishes the final business Outcome without
    independent observation.
    """

    schema_version: Literal[1] = 1
    capture_complete: bool = False
    terminal_observed: bool = False
    planned_turns: int = Field(ge=1)
    submission_acceptance: Literal["accepted", "rejected", "unknown"] | None = None
    task_fingerprint: str
    trial_id: str
    task_id: str
    task_name: DisplayName | None = None
    iteration: int
    session_id: str | None = None
    execution_status: ExecutionStatus
    outcome: Outcome = Field(default_factory=Outcome)
    error: str | None = None
    stop_result: str | None = None
    termination_reason: (
        Literal["agent_end", "condition_stop", "task_timeout", "turn_timeout"] | None
    ) = None
    stop_trigger: StopTrigger | None = None
    started_at: str | None = None
    finished_at: str | None = None
    duration: float = 0
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    turns: list[TurnResult] = Field(default_factory=list)


class AssessmentRecord(StrictModel):
    """An independent scoring attempt referencing unchanged execution facts."""

    schema_version: Literal[1] = 1
    assessment_id: str
    trial_id: str
    policy_version: Literal["all-graders-v1"] = "all-graders-v1"
    grader_fingerprint: str
    execution_fingerprint: str
    status: AssessmentStatus
    evaluation_status: EvaluationStatus
    grades: list[Grade] = Field(default_factory=list)
    error: str | None = None


class TrialResult(ExecutionRecord):
    """A presentation projection joining execution with one scoring attempt."""

    artifact_path: str | None = None
    assessment_id: str
    grader_fingerprint: str
    policy_version: str
    assessment_status: AssessmentStatus
    evaluation_status: EvaluationStatus
    grades: list[Grade] = Field(default_factory=list)
