"""Validate saved report views and query filters at the application boundary."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, field_validator

from xeval.domain.base import DisplayName, StrictModel
from xeval.domain.experiments import ExperimentManifest
from xeval.domain.observations import EvaluationRecord
from xeval.domain.results import AssessmentStatus, EvaluationStatus, ExecutionStatus, TrialResult
from xeval.domain.tasks import ConversationInput, GraderDefinition, TaskTags
from xeval.domain.templates import ResolvedTemplate

Count = Annotated[int, Field(ge=0, strict=True)]
_GRADER = TypeAdapter(GraderDefinition)
_TEMPLATE = TypeAdapter(ResolvedTemplate)


class TrialFilters(StrictModel):
    """Share search and optional domain status filters across HTTP and CLI reads."""

    search: str = ""
    execution: ExecutionStatus | None = None
    evaluation: EvaluationStatus | None = None


class UsageSummary(BaseModel):
    """Validate displayed totals while retaining the saved usage breakdown."""

    model_config = ConfigDict(extra="allow", strict=True)
    total_tokens: Count | None


class TaskPlan(StrictModel):
    """A batch's declared Task inputs and planned repetition count."""

    id: str
    name: DisplayName | None = None
    tags: TaskTags = Field(default_factory=list)
    input: ConversationInput
    planned_trials: Count


class BatchSummary(BaseModel):
    """Validate frontend-consumed metadata and retain other saved metrics."""

    model_config = ConfigDict(extra="allow", strict=True)
    schema_version: Literal[1]
    operation: Literal["run", "regrade"]
    batch_id: str
    started_at: str | None = None
    finished_at: str | None = None
    duration: float = Field(ge=0, allow_inf_nan=False)
    planned: Count
    started: Count
    passed: Count
    pass_rate: float | None = Field(ge=0, le=1, allow_inf_nan=False)
    execution: dict[ExecutionStatus, Count]
    assessment: dict[AssessmentStatus, Count]
    evaluation: dict[EvaluationStatus, Count]
    token_usage: UsageSummary
    evaluation_model_token_usage: UsageSummary
    experiment: ExperimentManifest
    trials: list[TrialResult]
    tasks: list[TaskPlan]
    source: str | None = None


class SavedEvaluationRecord(EvaluationRecord):
    """Validate the persisted public scoring view, including its schema marker."""

    schema_version: Literal[1]


class GradePreview(StrictModel):
    """Expose compact scoring facts without loading frozen templates or evidence."""

    grader_id: str
    status: Literal["passed", "failed", "indeterminate"]
    score: float | None
    threshold: float | None
    reason: str | None
    assertions_passed: int
    assertions_total: int


class TrialContentPreview(StrictModel):
    """Bound list content while distinguishing missing output from empty text."""

    input: str
    input_truncated: bool
    output: str | None = None
    output_truncated: bool = False
    output_error: str | None = None
    scoring: list[GradePreview]


class RowContentPreview(StrictModel):
    """Bound explicit Trial content for fixed-height Task and Trial cells."""

    trial_id: str | None
    iteration: int | None
    session_id: str | None
    input: str | None = Field(max_length=800)
    input_truncated: bool = False
    input_error: str | None = None
    output: str | None = Field(default=None, max_length=800)
    output_truncated: bool = False
    output_state: Literal["available", "empty", "unavailable", "not_started"]
    output_error: str | None = None


class ScoringConfiguration(StrictModel):
    """Validate selected grading definitions without reopening source templates."""

    schema_version: Literal[1]
    graders: list[dict[str, JsonValue]]
    runner_versions: dict[str, str]
    evaluation_model: dict[str, JsonValue] | None

    @field_validator("graders")
    @classmethod
    def validate_graders(cls, values: list[dict[str, JsonValue]]) -> list[dict[str, JsonValue]]:
        """Validate canonical definitions and frozen templates, rejecting duplicates."""
        identifiers = set()
        for value in values:
            definition = _GRADER.validate_python(
                {key: item for key, item in value.items() if key != "resolved_template"}
            )
            if definition.id in identifiers:
                raise ValueError("Saved grader IDs must be unique")
            identifiers.add(definition.id)
            if definition.type == "llm":
                if "resolved_template" not in value:
                    raise ValueError("Saved model graders require a frozen template")
                _TEMPLATE.validate_python(value["resolved_template"])
            elif "resolved_template" in value:
                raise ValueError("Only model graders have resolved templates")
        return values


class ReportFilters(TrialFilters):
    """Select matching saved Trials without changing full-Task metrics."""

    task_id: str = ""
    assessment: AssessmentStatus | None = None
    unstable: bool | None = None
    assessment_error: bool = False
    grader_id: str = ""
    grader_status: (
        Literal["passed", "failed", "unknown", "error", "cancelled", "not_present"] | None
    ) = None
    score_min: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    score_max: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    sort: Literal[
        "default", "failed_count", "score", "duration", "input_tokens", "output_tokens"
    ] = "default"
    direction: Literal["asc", "desc"] | None = None
    grader_columns: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("grader_columns")
    @classmethod
    def unique_columns(cls, values: list[str]) -> list[str]:
        """Require distinct nonempty opaque Grader identifiers."""
        if any(not value for value in values) or len(set(values)) != len(values):
            raise ValueError("Grader columns must be distinct nonempty IDs")
        return values

    @property
    def has_trial_conditions(self) -> bool:
        """Whether a matching Task must have at least one matching Trial."""
        return (
            any(
                value is not None
                for value in (
                    self.execution,
                    self.assessment,
                    self.evaluation,
                    self.grader_status,
                    self.score_min,
                    self.score_max,
                )
            )
            or bool(self.grader_id)
            or self.assessment_error
        )

    def validate_combination(self) -> None:
        """Reject score controls that do not identify one Grader."""
        if (
            self.grader_status is not None
            or self.score_min is not None
            or self.score_max is not None
            or self.sort == "score"
        ) and not self.grader_id:
            raise ValueError("A Grader is required")
        if (
            self.score_min is not None
            and self.score_max is not None
            and self.score_min > self.score_max
        ):
            raise ValueError("Score range is reversed")


class MetricMean(StrictModel):
    """A full-Task mean and its independently reported observation coverage."""

    value: float | None = Field(allow_inf_nan=False)
    known: Count
    total: Count


class TaskPerformance(StrictModel):
    """Independent duration and input/output usage means."""

    duration: MetricMean
    input_tokens: MetricMean
    output_tokens: MetricMean


class SelectedReliability(StrictModel):
    """One selected-k estimate using all started Trials."""

    k: int = Field(ge=1, le=2147483647)
    n: Count
    planned: Count
    passed: Count
    scope: Literal["all_started"] = "all_started"
    pass_at_k: float | None
    pass_pow_k: float | None
    insufficient_samples: bool


GradeBucket = Literal["passed", "failed", "unknown", "error", "cancelled", "not_present"]
GradeStatus = Literal["passed", "failed", "indeterminate"]
GradeIssue = Literal["insufficient_evidence", "grader_error", "cancelled"]
Score = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class GradeFact(StrictModel):
    """One exact Grader's safe bounded facts for selected content or summary."""

    grader_id: str
    status: GradeStatus
    issue: GradeIssue | None
    score: Score | None
    threshold: Score | None
    reason_preview: str = Field(max_length=160)
    reason_truncated: bool


class TaskGraderCell(StrictModel):
    """Full-Task status, score and assertion coverage for one Grader ID."""

    grader_id: str
    counts: dict[GradeBucket, Count]
    score: MetricMean
    assertions_passed: Count
    assertions_total: Count
    assertion_grades: Count
    recorded_count: Count
    total_trials: Count


class TrialGraderCell(StrictModel):
    """One Trial's present or absent result for an exact Grader ID."""

    grader_id: str
    present: bool
    bucket: GradeBucket
    status: GradeStatus | None
    issue: GradeIssue | None
    score: Score | None
    threshold: Score | None
    assertions_passed: Count
    assertions_total: Count


class ScoreSummary(StrictModel):
    """Bounded list-row Grader facts without full explanations or definitions."""

    counts: dict[GradeBucket, Count]
    total: Count
    entries: list[GradeFact] = Field(max_length=2)
    reason_preview: str = Field(max_length=160)


class TaskReportRow(StrictModel):
    """A compact Task row whose statistics precede filters and pagination."""

    task_id: str
    task_name: str
    planned: Count
    started: Count
    passed: Count
    execution_counts: dict[ExecutionStatus, Count]
    assessment_counts: dict[AssessmentStatus, Count]
    evaluation_counts: dict[EvaluationStatus, Count]
    unstable: bool
    matching_trials: Count
    performance: TaskPerformance
    reliability: SelectedReliability
    identity_warning: str | None
    selected_grader_score: MetricMean | None
    grader_cells: list[TaskGraderCell]


class CompactTrialRow(StrictModel):
    """A bounded saved-Trial projection without content or private paths."""

    trial_id: str
    task_id: str
    task_name: str | None
    iteration: int
    assessment_id: str
    session_id: str | None
    execution_status: ExecutionStatus
    assessment_status: AssessmentStatus
    evaluation_status: EvaluationStatus
    task_fingerprint: str
    grader_fingerprint: str
    policy_version: str
    duration: float | None = Field(allow_inf_nan=False)
    token_usage: dict[str, float | None]
    identity_warning: str | None
    score_summary: ScoreSummary
    grader_cells: list[TrialGraderCell]


class TrialPageLocation(StrictModel):
    """Scoped page offsets needed to reveal a navigation destination."""

    task_id: str
    task_offset: Count
    trial_offset: Count
    child_offset: Count


class TrialNavigation(StrictModel):
    """A Trial's neighbors within the complete ordered matching result set."""

    previous_trial_id: str | None = None
    next_trial_id: str | None = None
    previous_location: TrialPageLocation | None = None
    next_location: TrialPageLocation | None = None
    position: int | None = Field(default=None, ge=1)
    total: Count
    task_id: str
    selected_in_scope: bool
