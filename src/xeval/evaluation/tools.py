"""Evaluate tool invocations without mixing calls or inferring business success."""

from collections.abc import Sequence

from xeval.domain.events import Event
from xeval.domain.matching import matches_fields
from xeval.domain.observations import CapturedFrameStatus
from xeval.domain.results import AssertionResult
from xeval.domain.rules import ToolCalledConfig


def _key(event: Event) -> tuple:
    """Keep identical call IDs isolated by session, turn and delegation context."""
    return (
        event.session_id,
        event.turn_index,
        event.turn_id,
        event.scope,
        event.parent_call_id,
        event.call_id,
    )


def _call_verdict(
    call: Event, config: ToolCalledConfig, events: Sequence[Event]
) -> AssertionResult:
    """Assess one complete invocation and its uniquely associated tool result."""
    ids = [call.evidence_id]
    arguments_missing = bool(config.arguments or config.alternatives) and not isinstance(
        call.input, dict
    )
    if (config.arguments or config.alternatives) and not arguments_missing:
        valid = matches_fields(call.input, config.arguments)
        if config.alternatives:
            valid = valid and any(
                matches_fields(call.input, alternative) for alternative in config.alternatives
            )
        if not valid:
            return AssertionResult(
                status="failed",
                reason="This invocation violates the argument requirements.",
                evidence_ids=ids,
            )
    if config.result is not None:
        if not call.call_id:
            return AssertionResult(
                status="indeterminate",
                reason="Invocation has no call ID for result correlation.",
                evidence_ids=ids,
            )
        related = [
            event
            for event in events
            if event.kind in {"tool_call", "tool_result"} and _key(event) == _key(call)
        ]
        calls = [event for event in related if event.kind == "tool_call"]
        results = [event for event in related if event.kind == "tool_result"]
        ids = list(dict.fromkeys(event.evidence_id for event in related))
        if len(calls) != 1 or len(results) != 1:
            return AssertionResult(
                status="indeterminate",
                reason="A unique call/result pair was not observed.",
                evidence_ids=ids,
            )
        result = results[0]
        if next(index for index, event in enumerate(events) if event is result) < next(
            index for index, event in enumerate(events) if event is call
        ):
            return AssertionResult(
                status="indeterminate",
                reason="Result arrived before its associated invocation.",
                evidence_ids=ids,
            )
        if result.tool_name is not None and result.tool_name != call.tool_name:
            return AssertionResult(
                status="indeterminate",
                reason="Linked result reports a different tool name.",
                evidence_ids=ids,
            )
        if result.status == "unknown":
            return AssertionResult(
                status="indeterminate",
                reason="Tool result did not report an authoritative status.",
                evidence_ids=ids,
            )
        if result.status != config.result.status:
            return AssertionResult(
                status="failed",
                reason="Linked tool result has the wrong execution status.",
                evidence_ids=ids,
            )
        if config.result.output:
            if result.output is None:
                return AssertionResult(
                    status="indeterminate",
                    reason="Structured tool output was not reported.",
                    evidence_ids=ids,
                )
            if not matches_fields(result.output, config.result.output):
                return AssertionResult(
                    status="failed",
                    reason="Linked tool output violates required fields.",
                    evidence_ids=ids,
                )
    if arguments_missing:
        return AssertionResult(
            status="indeterminate",
            reason="Tool arguments were not reported as an object.",
            evidence_ids=ids,
        )
    return AssertionResult(
        status="passed",
        reason="One invocation satisfies all argument and linked-result requirements.",
        evidence_ids=ids,
    )


def evaluate_tool(
    config: ToolCalledConfig,
    evidence: Sequence[CapturedFrameStatus],
    events: Sequence[Event],
    complete: bool,
) -> AssertionResult:
    """Apply count and quantifier constraints while retaining capture uncertainty."""
    calls = [
        event
        for event in events
        if event.kind == "tool_call"
        and event.tool_name == config.tool
        and (config.turn_index is None or event.turn_index == config.turn_index)
        and (config.scope is None or event.scope == config.scope)
    ]
    ids = list(dict.fromkeys(event.evidence_id for event in calls))
    uncertain = not complete or any(item.parse_error is not None for item in evidence)
    count = len(calls)
    if config.count.max is not None and count > config.count.max:
        return AssertionResult(
            status="failed",
            reason=f"Observed {count} invocations; maximum is {config.count.max}.",
            evidence_ids=ids,
        )
    selected = calls[:1] if config.match == "first" else calls
    verdicts = [_call_verdict(call, config, events) for call in selected]
    if config.match == "all" and any(item.status == "failed" for item in verdicts):
        return next(item for item in verdicts if item.status == "failed")
    if count < config.count.min:
        return AssertionResult(
            status="indeterminate" if uncertain else "failed",
            reason=f"Observed {count} invocations; minimum is {config.count.min}.",
            evidence_ids=ids,
        )
    if config.count.max == 0:
        return AssertionResult(
            status="indeterminate" if uncertain else "passed",
            reason="No selected invocation was observed.",
            evidence_ids=ids,
        )
    if config.match == "first" and selected:
        preceding = []
        for frame in evidence:
            if frame.id == selected[0].evidence_id:
                break
            preceding.append(frame)
        if any(frame.parse_error is not None for frame in preceding):
            return AssertionResult(
                status="indeterminate",
                reason="Malformed earlier evidence makes the first invocation uncertain.",
                evidence_ids=ids,
            )
    if config.match == "first" and verdicts and verdicts[0].status == "failed":
        return verdicts[0]
    if uncertain and (config.match == "all" or config.count.max is not None):
        return AssertionResult(
            status="indeterminate",
            reason="Incomplete capture cannot establish the upper count or all-call requirements.",
            evidence_ids=ids,
        )
    if config.match == "any" and any(item.status == "passed" for item in verdicts):
        return next(item for item in verdicts if item.status == "passed")
    if any(item.status == "indeterminate" for item in verdicts):
        return next(item for item in verdicts if item.status == "indeterminate")
    if config.match == "first" and verdicts:
        return verdicts[0]
    if config.match == "all" and verdicts:
        return AssertionResult(
            status="passed",
            reason="All selected invocations satisfy the requirements.",
            evidence_ids=list(
                dict.fromkeys(identifier for item in verdicts for identifier in item.evidence_ids)
            ),
        )
    return AssertionResult(
        status="indeterminate" if uncertain else "failed",
        reason="No invocation satisfies the requirements.",
        evidence_ids=ids,
    )
