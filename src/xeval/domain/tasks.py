"""Define tasks contracts without transport or presentation dependencies."""

from collections.abc import Sequence
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    Field,
    JsonValue,
    PrivateAttr,
    TypeAdapter,
    field_validator,
    model_validator,
)

from xeval.domain.base import DisplayName, StrictModel
from xeval.domain.rules import Assertion, CanonicalFieldRules, Condition
from xeval.domain.templates import ResolvedTemplate


def _unique_tags(tags: list[str]) -> list[str]:
    """Reject duplicate normalized labels while retaining their display order."""
    if len(tags) != len(set(tags)):
        raise ValueError("tags must be unique")
    return tags


TaskTags = Annotated[list[DisplayName], AfterValidator(_unique_tags)]


class EventConditionConfig(CanonicalFieldRules):
    """Select at least one public event field as a stopping boundary."""

    where: dict[str, Condition] = Field(min_length=1)


class TimeoutConditionConfig(StrictModel):
    """A finite positive total Trial execution budget in seconds."""

    seconds: float = Field(gt=0, allow_inf_nan=False)


class EventStopCondition(StrictModel):
    """Stop at the first canonical event satisfying the typed event config."""

    id: DisplayName
    name: DisplayName
    kind: Literal["event"]
    config: EventConditionConfig


class TimeoutStopCondition(StrictModel):
    """Bound total Trial execution time with a typed timeout config."""

    id: DisplayName
    name: DisplayName
    kind: Literal["timeout"]
    config: TimeoutConditionConfig


StopCondition = Annotated[EventStopCondition | TimeoutStopCondition, Field(discriminator="kind")]


class StopTrigger(StrictModel):
    """Identify the configured condition and observed facts causing a stop."""

    condition_id: str
    condition_name: str
    condition_kind: Literal["event", "timeout"]
    evidence_id: str | None = None
    event_id: str | None = None
    turn_index: int | None = None
    event_kind: str | None = None
    elapsed_seconds: float = Field(ge=0)


class ConversationTurn(StrictModel):
    """One user input with its own execution timeout in seconds."""

    prompt: str = Field(min_length=1)
    timeout: float = Field(default=600, gt=0, allow_inf_nan=False)


class ConversationInput(StrictModel):
    """Ordered user inputs executed sequentially in the same Agent session."""

    turns: list[ConversationTurn] = Field(min_length=1)

    @property
    def text(self) -> str:
        """Render configured inputs for evaluation without claiming submission."""
        return "\n\n".join(
            f"Turn {index} user input:\n{turn.prompt}"
            for index, turn in enumerate(self.turns, start=1)
        )


class InteractionRule(CanonicalFieldRules):
    """An explicit response to a selected interactive request."""

    event_type: Literal["approvalRequest", "confirm", "pendingTool"]
    response: dict[str, JsonValue]

    @field_validator("response")
    @classmethod
    def prevent_context_override(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        """Prevent a response from replacing adapter-owned routing identifiers."""
        if {
            "sessionId",
            "type",
            "origin",
            "toolUseId",
            "interactionId",
            "questionId",
            "clientRequestId",
        } & value.keys():
            raise ValueError("response must contain only response data, not request routing fields")
        return value

    @model_validator(mode="after")
    def validate_response(self) -> "InteractionRule":
        """Validate event-specific response data before remote execution.

        Confirm accepts explicit answers or one answer bound to questionId.
        Correlation IDs always belong to the adapter.
        """
        keys = set(self.response)
        if self.event_type == "approvalRequest":
            if keys != {"decision"} or self.response["decision"] not in (
                "allow",
                "allow_for_session",
                "deny",
                "abort",
                "decline",
            ):
                raise ValueError("approval response requires one supported decision")
        elif self.event_type == "confirm":
            if keys not in ({"answer"}, {"answers"}):
                raise ValueError("confirm response requires exactly one of answer or answers")
            if "answer" in keys and not isinstance(self.response["answer"], str):
                raise ValueError("answer must be a string")
            if "answers" in keys and not isinstance(self.response["answers"], dict):
                raise ValueError("answers must be an object")
        elif keys != {"toolResult"}:
            raise ValueError("pendingTool response requires toolResult")
        return self


class Grader(StrictModel):
    """Code-based scoring logic containing conjunctive transcript assertions.

    Score is passed assertions divided by all assertions; failed and indeterminate
    checks remain in the denominator. Passing still requires every assertion.
    These graders evaluate observed evidence deterministically. LLMGrader provides
    a separate model-based contract; human graders are not implemented.
    """

    id: DisplayName
    name: DisplayName | None = None
    type: Literal["code"] = "code"
    assertions: list[Assertion] = Field(min_length=1)


class LLMGrader(StrictModel):
    """An opt-in rubric judged by an independently configured language model.

    Threshold includes equality. Reference text is optional; include controls
    which observed task data is disclosed. No hidden reasoning or environment
    state is inferred. Missing evidence or unknown verdicts remain indeterminate.
    """

    id: DisplayName
    name: DisplayName | None = None
    type: Literal["llm"]
    evaluator: Literal[
        "TaskCompletion",
        "GoalAccuracy",
        "StepEfficiency",
        "PlanQuality",
        "PlanAdherence",
        "Factuality",
        "Custom",
    ] = "Custom"
    template: DisplayName | None = None
    rubric: DisplayName | None = None
    parameters: dict[str, JsonValue] = Field(default_factory=dict)
    _resolved_template: ResolvedTemplate | None = PrivateAttr(default=None)

    @property
    def resolved_template(self) -> ResolvedTemplate | None:
        """The preflight template, excluded from serialized Task configuration."""
        return self._resolved_template

    @resolved_template.setter
    def resolved_template(self, value: ResolvedTemplate) -> None:
        """Pin the reviewed template for this grader's execution lifecycle."""
        self._resolved_template = value

    threshold: float = Field(default=0.7, ge=0, le=1, allow_inf_nan=False)
    reference: DisplayName | None = None
    include: list[Literal["input", "output", "transcript"]] = Field(
        default_factory=lambda: ["input", "output"], min_length=1
    )

    @field_validator("include")
    @classmethod
    def unique_inputs(cls, value: list[str]) -> list[str]:
        """Require each selected input once to keep disclosure unambiguous."""
        if len(value) != len(set(value)):
            raise ValueError("include entries must be unique")
        return value

    @model_validator(mode="after")
    def validate_template_selection(self) -> "LLMGrader":
        """Require custom instructions and prevent overriding built-in templates."""
        if self.evaluator == "Custom" and not (self.template or self.rubric):
            raise ValueError("Custom evaluator requires a YAML template or inline rubric")
        if self.evaluator != "Custom" and self.template is not None:
            raise ValueError("template is available only for Custom evaluators")
        return self


GraderDefinition = Annotated[Grader | LLMGrader, Field(discriminator="type")]


class Task(StrictModel):
    """One test with defined input and success criteria grouped into graders.

    Stop conditions are disjunctive event checkpoints or total time limits;
    each input owns its independent per-turn timeout. Repetition belongs to
    batch options, not to the task definition. Tags are classification metadata
    excluded from execution and experiment fingerprints.
    """

    id: str = Field(min_length=1)
    name: DisplayName | None = None
    tags: TaskTags = Field(default_factory=list)
    input: ConversationInput
    graders: list[GraderDefinition] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_graders(self) -> "Task":
        """Require unambiguous grader identifiers within a task."""
        identifiers = [grader.id for grader in self.graders]
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("grader IDs must be unique within a task")
        return self

    stop_conditions: list[StopCondition] = Field(default_factory=list)

    @field_validator("stop_conditions")
    @classmethod
    def unique_stop_conditions(cls, value: list[StopCondition]) -> list[StopCondition]:
        """Require stable, unique condition IDs within a Task."""
        identifiers = [condition.id for condition in value]
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("stop condition IDs must be unique within a task")
        return value

    interactions: list[InteractionRule] = Field(default_factory=list)


def select_tasks(tasks: Sequence[Task], tags: Sequence[str] = ()) -> list[Task]:
    """Select tasks containing every exact, case-sensitive tag after validation.

    Empty selection criteria retain all tasks. Tag whitespace is stripped;
    invalid or repeated labels raise ValueError, as in Task definitions.
    The caller must validate the complete source before selecting tasks.
    """
    selected_tags = set(TypeAdapter(TaskTags).validate_python(list(tags)))
    return [task for task in tasks if selected_tags.issubset(task.tags)]


class BatchOptions(StrictModel):
    """Batch repetition, concurrency and whether captured Trials are graded."""

    repeat: int = Field(default=1, gt=0)
    concurrency: int = Field(default=1, gt=0)
    grade: bool = True
