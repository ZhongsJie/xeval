"""Define events contracts without transport or presentation dependencies."""

from typing import Any, Literal

from pydantic import Field, JsonValue, model_validator

from xeval.domain.base import StrictModel


class Evidence(StrictModel):
    """One original SSE frame with a stable local evidence identifier.

    data_present distinguishes a JSON null payload from a frame without a data
    field. It defaults to true for callers constructing parsed evidence directly.
    turn_index identifies the attempted input during which the frame was received;
    replayed raw frames retain their original payload unchanged. captured_at is
    the wall-clock receive time (Unix epoch seconds) and captured_monotonic the
    monotonic clock at the same instant, both optional for replaying persisted
    frames that predate timing capture.
    """

    schema_version: Literal[1] = 1
    id: str
    raw: str
    # SSE comments have no JSON payload; a JSON null still has a payload.
    data_present: bool = True
    data: JsonValue = None
    parse_error: str | None = None
    event_id: str | None = None
    captured_at: float | None = Field(default=None, ge=0)
    captured_monotonic: float | None = Field(default=None, ge=0)
    turn_index: int | None = Field(default=None, ge=1)


class TokenUsage(StrictModel):
    """Reported token counts; None means unavailable, not zero.

    Cache and reasoning counts are breakdowns, never added again to totals.
    evidence_ids identifies the authoritative terminal records.
    """

    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    cache_read_input_tokens: int | None = Field(default=None, ge=0)
    cache_creation_input_tokens: int | None = Field(default=None, ge=0)
    reasoning_output_tokens: int | None = Field(default=None, ge=0)
    evidence_ids: list[str] = Field(default_factory=list)


class Event(StrictModel):
    """One canonical public execution fact linked to original evidence.

    Adapters populate message roles/formats, public plans, tool facts and routing
    before evaluation. data is a diagnostic payload for protocol control/reporting
    only; evaluators must not inspect it or reconstruct hidden reasoning from it.
    captured_at and captured_monotonic inherit the source frame receive time for
    per-step latency; both are None for facts constructed without timing evidence.
    """

    schema_version: Literal[1] = 1
    terminal_status: Literal["completed", "error", "cancelled"] | None = None
    interaction_id: str | None = None
    kind: Literal[
        "message",
        "reasoning",
        "tool_call",
        "tool_result",
        "interaction",
        "error",
        "end",
        "plan",
        "handoff",
    ]
    evidence_id: str
    token_usage: TokenUsage | None = None
    session_id: str | None = None
    turn_id: str | None = None
    turn_index: int | None = Field(default=None, ge=1)
    event_id: str | None = None
    captured_at: float | None = Field(default=None, ge=0)
    captured_monotonic: float | None = Field(default=None, ge=0)
    call_id: str | None = None
    parent_call_id: str | None = None
    scope: Literal["root", "subagent"] = "root"
    tool_name: str | None = None
    message_role: Literal["assistant", "user", "tool", "system"] = "assistant"
    message_format: Literal["snapshot", "delta"] = "snapshot"
    plan_steps: list[str] = Field(default_factory=list)
    plan_statuses: list[str | None] = Field(default_factory=list)
    source_agent: str | None = None
    target_agent: str | None = None
    interaction_type: str | None = None
    input: JsonValue = None
    output: JsonValue = None
    status: Literal["success", "error", "unknown"] = "unknown"
    data: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_control_facts(self) -> "Event":
        """Require canonical terminal state and interaction kind at the protocol seam."""
        if (self.kind == "end") != (self.terminal_status is not None):
            raise ValueError("terminal_status is required exactly for end events")
        if self.kind == "interaction" and not self.interaction_type:
            raise ValueError("interaction events require interaction_type")
        return self
