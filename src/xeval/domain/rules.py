"""Define rules contracts without transport or presentation dependencies."""

from typing import Annotated, Literal

from pydantic import (
    Field,
    JsonValue,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

from xeval.domain.base import DisplayName, StrictModel


def parse_path(path: str) -> list[str]:
    """Parse a dotted path or JSON Pointer, rejecting malformed paths.

    Numeric components select array indices when the current value is an array.
    JSON Pointer supports escaped object keys, including keys containing dots.
    """
    if path.startswith("/"):
        parts = path[1:].split("/")
        for part in parts:
            rest = part.replace("~0", "").replace("~1", "")
            if "~" in rest:
                raise ValueError("invalid JSON Pointer escape")
        return [part.replace("~1", "/").replace("~0", "~") for part in parts]
    if not path or any(not part for part in path.split(".")):
        raise ValueError("field path must contain nonempty components")
    if any(char in path for char in "*[]"):
        raise ValueError("wildcards and bracket paths are not supported")
    return path.split(".")


class Condition(StrictModel):
    """Conjunctive predicates for one JSON field, including explicit null values."""

    exists: bool | None = None
    equals: JsonValue = None
    type: Literal["string", "number", "boolean", "object", "array", "null"] | None = None
    non_null: bool | None = None
    non_empty: bool | None = None
    contains: JsonValue = None

    @model_validator(mode="after")
    def check_predicates(self) -> "Condition":
        """Reject empty conditions and null predicate switches."""
        if not self.model_fields_set:
            raise ValueError("at least one condition is required")
        for name in self.model_fields_set - {"equals", "contains"}:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self

    @model_serializer(mode="wrap")
    def serialize_predicates(self, handler: SerializerFunctionWrapHandler) -> dict[str, JsonValue]:
        """Serialize only explicit predicates, preserving null and false semantics.

        Defaults mean an absent predicate, not an instruction to compare with
        null. This contract also applies when nested inside Task snapshots,
        scoring configurations and content fingerprints.
        """
        return {
            name: value for name, value in handler(self).items() if name in self.model_fields_set
        }


class FieldRules(StrictModel):
    """Shared selectors for JSON event fields."""

    where: dict[str, Condition] = Field(default_factory=dict)

    @field_validator("where")
    @classmethod
    def validate_paths(cls, value: dict[str, Condition]) -> dict[str, Condition]:
        """Reject invalid field paths before any remote execution."""
        for path in value:
            parse_path(path)
        return value


class CanonicalFieldRules(FieldRules):
    """Select public event fields, excluding diagnostic vendor payloads."""

    @field_validator("where")
    @classmethod
    def reject_raw_payload_paths(cls, value: dict[str, Condition]) -> dict[str, Condition]:
        """Reject access to raw payloads after validating field paths."""
        if any(parse_path(path)[0] == "data" for path in value):
            raise ValueError("event rules cannot access raw data; use canonical fields")
        return value


class CallCount(StrictModel):
    """Bounds on all selected invocations, including those with wrong arguments."""

    min: int = Field(default=1, ge=0)
    max: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_range(self) -> "CallCount":
        """Require a consistent inclusive count interval."""
        if self.max is not None and self.max < self.min:
            raise ValueError("max must be greater than or equal to min")
        return self


class ToolResultConfig(StrictModel):
    """Require an independently reported status and fields on the linked result."""

    status: Literal["success", "error"] = "success"
    output: dict[str, Condition] = Field(default_factory=dict)

    @field_validator("output")
    @classmethod
    def validate_output_paths(cls, value: dict[str, Condition]) -> dict[str, Condition]:
        """Validate paths relative to the structured tool output."""
        return FieldRules.validate_paths(value)


class ToolCalledConfig(StrictModel):
    """Constrain invocations and same-call arguments with optional linked results.

    Count includes every selected tool-name invocation. Match applies argument
    and result requirements to any/all/first selected invocation. An explicit
    zero-count requirement is supported without vacuous argument matching.
    """

    tool: str = Field(min_length=1)
    arguments: dict[str, Condition] = Field(default_factory=dict)
    alternatives: list[dict[str, Condition]] | None = Field(default=None, min_length=1)
    count: CallCount = Field(default_factory=CallCount)
    match: Literal["any", "all", "first"] = "any"
    result: ToolResultConfig | None = None
    turn_index: int | None = Field(default=None, ge=1)
    scope: Literal["root", "subagent"] | None = None

    @field_validator("arguments")
    @classmethod
    def validate_argument_paths(cls, value: dict[str, Condition]) -> dict[str, Condition]:
        """Validate paths relative to one invocation's structured arguments."""
        return FieldRules.validate_paths(value)

    @field_validator("alternatives")
    @classmethod
    def validate_alternatives(
        cls, value: list[dict[str, Condition]] | None
    ) -> list[dict[str, Condition]] | None:
        """Require nonempty alternative argument sets with valid paths."""
        if value is not None:
            for alternative in value:
                if not alternative:
                    raise ValueError("alternative argument sets cannot be empty")
                FieldRules.validate_paths(alternative)
        return value

    @model_validator(mode="after")
    def validate_zero_count(self) -> "ToolCalledConfig":
        """Keep a no-call assertion independent of arguments and result requirements."""
        if self.count.max == 0 and (self.arguments or self.alternatives or self.result):
            raise ValueError("zero-count assertions cannot require arguments or results")
        return self


class TextAssertionConfig(StrictModel):
    """Require literal text in a public assistant message."""

    contains: str = Field(min_length=1)


class EventAssertionConfig(CanonicalFieldRules):
    """Apply a quantifier and required predicates to selected public events.

    First selects by evidence arrival order after applying where predicates.
    """

    match: Literal["any", "all", "first"] = "any"
    require: dict[str, Condition] = Field(min_length=1)

    @field_validator("require")
    @classmethod
    def validate_required_paths(cls, value: dict[str, Condition]) -> dict[str, Condition]:
        """Validate required paths using the same rules as event selectors."""
        return cls.reject_raw_payload_paths(cls.validate_paths(value))


class ToolCalled(StrictModel):
    """A named tool invocation assertion with typed configuration."""

    kind: Literal["tool_called"]
    name: DisplayName | None = None
    config: ToolCalledConfig


class EventAssertion(StrictModel):
    """A named event assertion with typed selection and predicate configuration."""

    kind: Literal["event"]
    name: DisplayName | None = None
    config: EventAssertionConfig


class TextAssertion(StrictModel):
    """A named public text assertion with typed configuration."""

    kind: Literal["text"]
    name: DisplayName | None = None
    config: TextAssertionConfig


Assertion = Annotated[ToolCalled | EventAssertion | TextAssertion, Field(discriminator="kind")]
