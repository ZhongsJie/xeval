"""Define canonical public observations independent of Agent wire data."""

from typing import Literal, TypedDict

from pydantic import Field, JsonValue

from xeval.domain.base import StrictModel
from xeval.domain.tasks import StopTrigger


class ObservedStep(StrictModel):
    """One ordered, public execution step with traceable evidence provenance."""

    kind: Literal[
        "message",
        "reasoning",
        "tool_call",
        "tool_result",
        "interaction",
        "plan",
        "handoff",
        "error",
    ]
    evidence_id: str
    turn_index: int | None = Field(default=None, ge=1)
    call_id: str | None = None
    parent_call_id: str | None = None
    scope: Literal["root", "subagent"] = "root"
    tool_name: str | None = None
    input: JsonValue = None
    output: JsonValue = None
    status: Literal["success", "error", "unknown"] = "unknown"
    source_agent: str | None = None
    target_agent: str | None = None
    interaction_type: str | None = None
    plan_steps: list[str] = Field(default_factory=list)
    plan_statuses: list[str | None] = Field(default_factory=list)
    message_format: Literal["snapshot", "delta"] = "snapshot"
    message_role: Literal["assistant", "user", "tool", "system"] = "assistant"


class CapturedFrameStatus(StrictModel):
    """Capture integrity metadata without any Agent frame payload."""

    id: str
    parse_error: str | None = None


class ExecutionMetadata(TypedDict, total=False):
    """Known capture status fields accepted by canonical observation projection."""

    status: str
    capture_complete: bool
    terminal_observed: bool
    termination_reason: str | None
    stop_trigger: StopTrigger | None
    scope: str
    attempted_turns: int
    planned_turns: int


class ExecutionCoverage(StrictModel):
    """Capture health, distinct from business success or hidden Agent activity."""

    status: str = "unknown"
    capture_complete: bool = False
    terminal_observed: bool = False
    termination_reason: str | None = None
    stop_trigger: StopTrigger | None = None
    attempted_turns: int = Field(default=0, ge=0)
    planned_turns: int = Field(default=0, ge=0)
    scope: str = "Public adapter-observed activity only; hidden activity is unavailable."


class EvaluationRecord(StrictModel):
    """A provider-independent Trial view, excluding raw payload and hidden reasoning."""

    input: str
    output: str = ""
    transcript: list[ObservedStep] = Field(default_factory=list)
    steps: list[ObservedStep] = Field(default_factory=list)
    plan: list[str] = Field(default_factory=list)
    execution: ExecutionCoverage = Field(default_factory=ExecutionCoverage)
