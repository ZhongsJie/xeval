from typing import Any

import pytest
from pydantic import JsonValue

from xeval.domain.events import Event, Evidence
from xeval.domain.matching import json_equal, matches_fields
from xeval.domain.results import AssertionResult
from xeval.domain.rules import Assertion, Condition, EventAssertion, TextAssertion, ToolCalled
from xeval.evaluation.assertions import evaluate


def _evaluate(
    assertion: Assertion, evidence: list[Evidence], events: list[Event], complete: bool
) -> AssertionResult:
    """Normalize fixture records at the adapter seam before evaluating facts."""
    import httpx
    from pydantic import SecretStr

    from xeval.adapters.xagent import XAgentAdapter
    from xeval.config.agent import ConnectionConfig

    client = httpx.AsyncClient()
    adapter = XAgentAdapter(
        ConnectionConfig(base_url="http://agent.test", token=SecretStr("test")), client
    )
    normalized = []
    for item in evidence:
        normalized.extend(adapter.normalize(item, "s"))
    return evaluate(assertion, evidence, [*normalized, *events], complete)


def record(data: JsonValue, identifier: str = "e1", **kwargs: Any) -> Evidence:
    """Build an original frame fixture for explicit adapter normalization."""
    return Evidence(id=identifier, raw=f"data: {data}\n\n", data=data, **kwargs)


def rule(match: str = "any", **kwargs: Any) -> EventAssertion:
    """Build a canonical handoff assertion with required source and target."""
    return EventAssertion(
        kind="event",
        **kwargs,
        config={
            "match": match,
            "where": {"kind": Condition(equals="handoff")},
            "require": {
                "source_agent": Condition(non_null=True),
                "target_agent": Condition(type="string", non_empty=True),
            },
        },
    )


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        (True, 1, False),
        ([True], [1], False),
        ({"value": False}, {"value": 0}, False),
        (1, 1.0, True),
        (None, None, True),
        ("1", 1, False),
        ({"a": [1, {"b": True}]}, {"a": [1.0, {"b": True}]}, True),
    ],
)
def test_json_equality_has_no_boolean_numeric_coercion(left, right, expected):
    assert json_equal(left, right) is expected


def test_fields_are_checked_in_the_same_event():
    evidence = [
        record({"type": "handoff", "from": "a"}),
        record({"type": "handoff", "to": "b"}, "e2"),
    ]
    assert _evaluate(rule(), evidence, [], True).status == "failed"


def test_any_witness_remains_proven_when_incomplete():
    evidence = [record({"type": "handoff", "from": "", "to": "b"})]
    result = _evaluate(rule(), evidence, [], False)
    assert result.status == "passed"
    assert result.evidence_ids == ["e1"]


def test_all_counterexample_remains_proven_when_incomplete():
    result = _evaluate(rule("all"), [record({"type": "handoff", "from": "a"})], [], False)
    assert result.status == "failed"


@pytest.mark.parametrize("match", ["any", "all"])
def test_zero_selected_records_is_nonvacuous_failure(match):
    assert _evaluate(rule(match), [record({"type": "chat"})], [], True).status == "failed"


@pytest.mark.parametrize("match", ["any", "all"])
def test_bad_json_makes_unproven_structured_result_indeterminate(match):
    evidence = [Evidence(id="bad", raw="data: {\n\n", parse_error="invalid")]
    assert _evaluate(rule(match), evidence, [], True).status == "indeterminate"


def test_all_matching_records_must_pass_and_are_referenced():
    evidence = [
        record({"type": "handoff", "from": "a", "to": "b"}),
        record({"type": "handoff", "from": "b", "to": "c"}, "e2"),
        record({"type": "chat"}, "e3"),
    ]
    result = _evaluate(rule("all"), evidence, [], True)
    assert result.status == "passed"
    assert result.evidence_ids == ["e1", "e2"]


@pytest.mark.parametrize(
    ("data", "condition", "expected"),
    [
        ({}, {"exists": False}, True),
        ({}, {"equals": None}, False),
        ({"x": None}, {"equals": None}, True),
        ({"x": None}, {"exists": True}, True),
        ({"x": None}, {"non_null": True}, False),
        ({"x": ""}, {"non_empty": True}, False),
        ({"x": []}, {"non_empty": True}, False),
        ({"x": {}}, {"non_empty": True}, False),
        ({"x": 0}, {"non_empty": True}, True),
        ({"x": False}, {"non_empty": True}, True),
        ({"x": True}, {"type": "number"}, False),
        ({"x": "a"}, {"exists": True, "type": "string", "equals": "a"}, True),
        ({"x": "a"}, {"exists": True, "type": "string", "equals": "b"}, False),
    ],
)
def test_field_predicates_distinguish_missing_null_and_empty(data, condition, expected):
    assert matches_fields(data, {"x": Condition(**condition)}) is expected


@pytest.mark.parametrize(
    ("value", "wanted", "expected"),
    [
        ("abc", "b", True),
        ("123", 1, False),
        ([True], 1, False),
        ([None], None, True),
        ({"a": 1}, "a", True),
    ],
)
def test_contains_obeys_json_container_semantics(value, wanted, expected):
    assert matches_fields({"x": value}, {"x": Condition(contains=wanted)}) is expected


def test_paths_support_arrays_and_escaped_object_keys():
    data = {"items": [{"a/b": {"x.y": 3}}]}
    assert matches_fields(data, {"/items/0/a~1b/x.y": Condition(equals=3)})
    assert matches_fields(data, {"items.0": Condition(type="object")})
    assert matches_fields(data, {"items.2": Condition(exists=False)})
    assert matches_fields(data, {"items.-1": Condition(exists=False)})


def test_tool_assertion_uses_call_fact_not_result_or_chat_text():
    assertion = ToolCalled(kind="tool_called", config={"tool": "oa-search"})
    evidence = [record({"content": "oa-search"})]
    events = [Event(kind="tool_result", evidence_id="e1", tool_name="oa-search")]
    assert _evaluate(assertion, evidence, events, True).status == "failed"
    events.append(Event(kind="tool_call", evidence_id="e1", tool_name="oa-search"))
    result = _evaluate(assertion, evidence, events, False)
    assert result.status == "passed"
    assert result.evidence_ids == ["e1"]


def test_text_uses_normalized_outputs_and_never_raw_frames():
    assertion = TextAssertion(kind="text", config={"contains": "hello world"})
    evidence = [Evidence(id="raw", raw="hello world {", parse_error="invalid")]
    assert evaluate(assertion, evidence, [], True).status == "indeterminate"
    events = [Event(kind="message", evidence_id="answer", output="hello world")]
    assert evaluate(assertion, evidence, events, True).status == "passed"


def test_vendor_data_is_not_available_to_event_assertions():
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="canonical"):
        EventAssertion(kind="event", config={"require": {"data.type": Condition(equals="handoff")}})


@pytest.mark.parametrize("complete", [True, False])
@pytest.mark.parametrize("first_target, expected", [("xquick", "passed"), ("other", "failed")])
def test_first_handoff_ignores_later_correct_routes(complete, first_target, expected):
    assertion = EventAssertion(
        kind="event",
        config={
            "match": "first",
            "where": {"kind": Condition(equals="handoff")},
            "require": {
                "source_agent": Condition(equals="orchestrator"),
                "target_agent": Condition(equals="xquick"),
            },
        },
    )
    evidence = [
        record({"type": "chat"}, "chat"),
        record({"type": "handoff", "from": "orchestrator", "to": first_target}, "first"),
        record({"type": "handoff", "from": "orchestrator", "to": "xquick"}, "later"),
    ]
    result = _evaluate(assertion, evidence, [], complete)
    assert result.status == expected
    assert result.evidence_ids == ["first"]


@pytest.mark.parametrize("bad_before, expected", [(True, "indeterminate"), (False, "passed")])
def test_first_event_position_accounts_for_malformed_evidence(bad_before, expected):
    valid = record({"type": "handoff", "from": "a", "to": "b"})
    bad = Evidence(id="bad", raw="{", parse_error="invalid")
    evidence = [bad, valid] if bad_before else [valid, bad]
    assert _evaluate(rule("first"), evidence, [], True).status == expected


@pytest.mark.parametrize("complete, expected", [(True, "failed"), (False, "indeterminate")])
def test_first_requires_a_selected_event(complete, expected):
    assert _evaluate(rule("first"), [record({"type": "chat"})], [], complete).status == expected
