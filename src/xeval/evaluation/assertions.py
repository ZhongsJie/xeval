"""Evaluate static assertions using canonical execution facts only."""

from collections.abc import Sequence

from xeval.domain.events import Event
from xeval.domain.matching import matches_fields
from xeval.domain.observations import CapturedFrameStatus
from xeval.domain.results import AssertionResult
from xeval.domain.rules import (
    Assertion,
    EventAssertion,
    EventAssertionConfig,
    TextAssertion,
    ToolCalled,
)
from xeval.evaluation.tools import evaluate_tool


def _result(status: str, reason: str, ids: Sequence[str]) -> AssertionResult:
    """Build a verdict with unique evidence IDs in first-observed order."""
    return AssertionResult(status=status, reason=reason, evidence_ids=list(dict.fromkeys(ids)))


def _evaluate_event(
    config: EventAssertionConfig,
    evidence: Sequence[CapturedFrameStatus],
    events: Sequence[Event],
    complete: bool,
) -> AssertionResult:
    """Apply event quantifiers in arrival order, preserving evidence uncertainty.

    First checks only the earliest selected record. Malformed evidence before
    that record makes its position uncertain; later malformed records do not.
    """
    canonical = [event.model_dump(mode="json", exclude={"data"}) for event in events]
    matched = [item for item in canonical if matches_fields(item, config.where)]
    if config.match == "first" and matched:
        first = matched[0]
        for item in evidence:
            if item.id == first["evidence_id"]:
                break
            if item.parse_error is not None:
                return _result(
                    "indeterminate",
                    "Malformed earlier evidence may contain the first selected event.",
                    [item.id, first["evidence_id"]],
                )
        passed = matches_fields(first, config.require)
        return _result(
            "passed" if passed else "failed",
            "The first selected event satisfies the predicates."
            if passed
            else "The first selected event violates required predicates.",
            [first["evidence_id"]],
        )
    satisfying = [item for item in matched if matches_fields(item, config.require)]
    failures = [item for item in matched if not matches_fields(item, config.require)]
    uncertain = not complete or any(item.parse_error is not None for item in evidence)
    if config.match == "any" and satisfying:
        return _result(
            "passed", "An event satisfies every required predicate.", [satisfying[0]["evidence_id"]]
        )
    if config.match == "all" and failures:
        return _result(
            "failed", "A selected event violates required predicates.", [failures[0]["evidence_id"]]
        )
    if uncertain:
        return _result(
            "indeterminate",
            "Incomplete or malformed evidence may change the result.",
            [item.id for item in evidence],
        )
    if config.match == "all" and matched:
        return _result(
            "passed",
            "Every selected event satisfies the predicates.",
            [record["evidence_id"] for record in matched],
        )
    return _result(
        "failed",
        "No event satisfies the assertion."
        if config.match == "any"
        else "No events were selected.",
        [item.id for item in evidence],
    )


def _evaluate_verdict(
    assertion: Assertion,
    evidence: Sequence[CapturedFrameStatus],
    events: Sequence[Event],
    complete: bool,
) -> AssertionResult:
    """Evaluate one assertion and return its verdict with original evidence IDs.

    Args:
        assertion: A validated static rule.
        evidence: Canonical capture integrity metadata, without frame payloads.
        events: Normalized execution facts referencing original evidence.
        complete: Whether capture reached the task's declared assessment endpoint.

    Returns:
        A definitive verdict when observed evidence proves it; otherwise an
        indeterminate result if missing or malformed data could change the verdict.
    """
    if isinstance(assertion, EventAssertion):
        return _evaluate_event(assertion.config, evidence, events, complete)
    if isinstance(assertion, ToolCalled):
        return evaluate_tool(assertion.config, evidence, events, complete)
    elif isinstance(assertion, TextAssertion):
        matching = [
            event.evidence_id
            for event in events
            if event.kind == "message"
            and event.message_role == "assistant"
            and isinstance(event.output, str)
            and assertion.config.contains in event.output
        ]
        uncertain = not complete or any(item.parse_error is not None for item in evidence)
        reason = "Public response text"
    else:
        raise TypeError(f"Unsupported assertion: {type(assertion).__name__}")
    if matching:
        return _result("passed", f"{reason} was observed.", [matching[0]])
    if uncertain:
        return _result(
            "indeterminate",
            f"{reason} was not observed in incomplete evidence.",
            [record.id for record in evidence],
        )
    return _result("failed", f"{reason} was not observed.", [record.id for record in evidence])


def evaluate(
    assertion: Assertion,
    evidence: Sequence[CapturedFrameStatus],
    events: Sequence[Event],
    complete: bool,
) -> AssertionResult:
    """Evaluate a rule and retain its optional display name independently of criteria.

    Names never affect matching. Tool assertions exclusively match their tool
    field. Unnamed rules remain valid and results retain a null name.
    """
    result = _evaluate_verdict(assertion, evidence, events, complete)
    if isinstance(assertion, ToolCalled):
        result.reason = f"Tool {assertion.config.tool!r}: {result.reason}"
    result.name = assertion.name
    return result
