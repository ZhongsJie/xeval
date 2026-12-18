"""Check same-invocation arguments, count constraints and result correlation."""

import pytest

from xeval.domain.events import Event
from xeval.domain.observations import CapturedFrameStatus
from xeval.domain.rules import ToolCalledConfig
from xeval.evaluation.tools import evaluate_tool


def call(identifier: str = "call", **fields) -> Event:
    """Create a canonical invocation with independently configurable context."""
    return Event(
        kind="tool_call",
        evidence_id=fields.pop("evidence_id", identifier),
        tool_name="search",
        call_id=identifier,
        **fields,
    )


def result(identifier: str = "call", **fields) -> Event:
    """Create an authoritative result independently of its output wording."""
    return Event(
        kind="tool_result",
        evidence_id=fields.pop("evidence_id", "result"),
        tool_name="search",
        call_id=identifier,
        **fields,
    )


def assess(events: list[Event], complete: bool = True, malformed: bool = False, **config):
    """Evaluate tool requirements with explicit capture-integrity metadata."""
    evidence = [CapturedFrameStatus(id="bad", parse_error="Bad JSON")] if malformed else []
    evidence += [CapturedFrameStatus(id=event.evidence_id) for event in events]
    return evaluate_tool(ToolCalledConfig(tool="search", **config), evidence, events, complete)


@pytest.mark.parametrize(
    "arguments,status",
    [
        ({"type": "user", "keyword": "Li"}, "passed"),
        ({"type": "group", "keyword": "Li"}, "failed"),
        ({"type": "user"}, "failed"),
        (None, "indeterminate"),
    ],
)
def test_arguments_are_structured_and_checked_together(arguments, status):
    verdict = assess(
        [call(input=arguments)], arguments={"type": {"equals": "user"}, "keyword": {"equals": "Li"}}
    )
    assert verdict.status == status


def test_complementary_arguments_and_unrelated_success_cannot_be_spliced():
    events = [
        call("a", input={"type": "user", "keyword": "wrong"}),
        call("b", input={"type": "group", "keyword": "Li"}),
        result("b", status="success"),
    ]
    assert (
        assess(
            events, arguments={"type": {"equals": "user"}, "keyword": {"equals": "Li"}}, result={}
        ).status
        == "failed"
    )


def test_omitted_fields_and_explicit_legal_alternatives():
    config = {
        "arguments": {"reason": {"exists": False}},
        "alternatives": [{"member_names": {"equals": ["Li"]}}, {"member_ids": {"equals": ["u1"]}}],
    }
    assert assess([call(input={"member_ids": ["u1"]})], **config).status == "passed"
    assert (
        assess([call(input={"member_ids": ["u1"], "reason": "invented"})], **config).status
        == "failed"
    )


@pytest.mark.parametrize(
    "events,status",
    [
        ([call(), result(status="success", output={"ok": True})], "passed"),
        ([call(), result(status="error", output="success")], "failed"),
        ([call(), result(output="success")], "indeterminate"),
        ([call()], "indeterminate"),
        ([call(), result("different", status="success")], "indeterminate"),
        ([call("same"), call("same"), result("same", status="success")], "indeterminate"),
    ],
)
def test_only_unique_linked_result_can_establish_status(events, status):
    verdict = assess(events, result={})
    assert verdict.status == status
    if status == "passed":
        assert verdict.evidence_ids == ["call", "result"]


@pytest.mark.parametrize(
    "context",
    [
        {"turn_index": 2},
        {"session_id": "other"},
        {"scope": "subagent"},
        {"parent_call_id": "child"},
    ],
)
def test_reused_call_ids_do_not_cross_contexts(context):
    assert (
        assess([call(), result(status="success", **context)], result={}).status == "indeterminate"
    )


def test_count_includes_wrong_arguments_and_incomplete_capture_stays_unknown():
    events = [call("a", input={"type": "user"}), call("b", input={"type": "group"})]
    assert (
        assess(events, count={"max": 1}, arguments={"type": {"equals": "user"}}).status == "failed"
    )
    assert assess(events[:1], complete=False, count={"max": 1}).status == "indeterminate"
    assert assess(events[:1], complete=False).status == "passed"
    assert assess([], count={"min": 0, "max": 0}).status == "passed"
    assert assess([], complete=False, count={"min": 0, "max": 0}).status == "indeterminate"


def test_all_and_first_quantifiers_keep_order_and_capture_uncertainty():
    events = [call("a", input={"type": "group"}), call("b", input={"type": "user"})]
    config = {"arguments": {"type": {"equals": "user"}}}
    assert assess(events, match="any", **config).status == "passed"
    assert assess(events, match="all", **config).status == "failed"
    assert assess(events, match="first", **config).status == "failed"
    assert assess(events, malformed=True, match="first", **config).status == "indeterminate"
    assert assess(events[1:], complete=False, match="all", **config).status == "indeterminate"


def test_linked_result_output_and_turn_selection_are_explicit():
    events = [
        call(input={}, turn_index=1),
        result(status="success", turn_index=1, output={"count": 2}),
    ]
    assert (
        assess(events, turn_index=1, result={"output": {"count": {"equals": 2}}}).status == "passed"
    )
    assert assess(events, turn_index=2).status == "failed"
    assert assess(events, result={"output": {"count": {"equals": 3}}}).status == "failed"


def test_result_observed_before_call_does_not_prove_success():
    assert assess([result(status="success"), call()], result={}).status == "indeterminate"


@pytest.mark.parametrize(
    "config",
    [
        {"count": {"min": 2, "max": 1}},
        {"count": {"max": True}},
        {"arguments": {"a..b": {"equals": 1}}},
        {"alternatives": [{}]},
        {"count": {"min": 0, "max": 0}, "result": {}},
    ],
)
def test_invalid_tool_contracts_fail_before_execution(config):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ToolCalledConfig(tool="search", **config)


@pytest.mark.parametrize(
    "reported,expected",
    [({}, "unknown"), ({"error": False}, "success"), ({"error": True}, "error")],
)
async def test_adapter_normalizes_only_authoritative_result_status(reported, expected):
    import json

    import httpx

    from tests.integration.test_architecture import connection
    from xeval.adapters.xagent import XAgentAdapter

    async with httpx.AsyncClient() as client:
        adapter = XAgentAdapter(connection(), client)
        value = {
            "type": "toolResult",
            "toolName": "search",
            "toolUseId": "call",
            "output": "success",
            **reported,
        }
        evidence = adapter._parse("data: " + json.dumps(value) + "\n\n")
        assert adapter.normalize(evidence, "session")[0].status == expected


def test_observed_all_counterexample_fails_even_if_minimum_is_not_yet_observed():
    assert (
        assess(
            [call(input={"type": "wrong"})],
            complete=False,
            count={"min": 2},
            match="all",
            arguments={"type": {"equals": "user"}},
        ).status
        == "failed"
    )


def test_linked_result_error_proves_failure_even_when_arguments_are_unavailable():
    verdict = assess(
        [call(), result(status="error")],
        match="all",
        arguments={"type": {"equals": "user"}},
        result={},
    )
    assert verdict.status == "failed"


def test_remote_turn_ids_remain_isolated_within_the_same_input_turn():
    events = [
        call(turn_index=1, turn_id="remote-a"),
        result(turn_index=1, turn_id="remote-b", status="success"),
    ]
    assert assess(events, result={}).status == "indeterminate"
