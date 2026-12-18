import pytest
from pydantic import TypeAdapter, ValidationError

from xeval.domain.rules import (
    Assertion,
    EventAssertion,
    EventAssertionConfig,
    TextAssertionConfig,
    ToolCalledConfig,
)
from xeval.domain.tasks import EventConditionConfig


@pytest.mark.parametrize(
    ("kind", "config", "config_type"),
    [
        ("tool_called", {"tool": "search"}, ToolCalledConfig),
        ("text", {"contains": "answer"}, TextAssertionConfig),
        ("event", {"require": {"input.email": {"type": "string"}}}, EventAssertionConfig),
    ],
)
def test_kind_selects_typed_config_and_preserves_serialized_shape(kind, config, config_type):
    adapter = TypeAdapter(Assertion)
    value = {"kind": kind, "name": "Named check", "config": config}
    assertion = adapter.validate_python(value)
    assert isinstance(assertion.config, config_type)
    assert adapter.dump_python(assertion, exclude_unset=True) == value

    with pytest.raises(ValidationError):
        adapter.validate_python({"kind": kind, **config})
    with pytest.raises(ValidationError):
        adapter.validate_python({**value, **config})
    with pytest.raises(ValidationError):
        adapter.validate_python({**value, "config": {**config, "unexpected": True}})


@pytest.mark.parametrize(
    "value",
    [
        {"kind": "tool_called", "config": {"contains": "answer"}},
        {"kind": "text", "config": {"tool": "search"}},
        {"kind": "event", "config": {"tool": "search"}},
        {"kind": "tool_called", "config": {"tool": ""}},
        {"kind": "text", "config": {"contains": ""}},
        {"kind": "event", "config": {"require": {}}},
        {"kind": "event", "config": {"require": {"kind": {"equals": "end"}}, "match": "last"}},
        {"kind": "event", "config": None},
        {"kind": "unknown", "config": {}},
    ],
)
def test_invalid_or_mismatched_config_is_rejected(value):
    with pytest.raises(ValidationError):
        TypeAdapter(Assertion).validate_python(value)


@pytest.mark.parametrize("path", ["data.secret", "/data/secret", "input..email", "/input/~2"])
def test_event_selectors_and_requirements_share_canonical_path_validation(path):
    predicate = {path: {"exists": True}}
    with pytest.raises(ValidationError):
        EventConditionConfig(where=predicate)
    with pytest.raises(ValidationError):
        EventAssertionConfig(where=predicate, require={"kind": {"equals": "end"}})
    with pytest.raises(ValidationError):
        EventAssertionConfig(require=predicate)


def test_empty_assertion_selector_is_valid_but_empty_stop_selector_is_not():
    assertion = EventAssertion(kind="event", config={"require": {"kind": {"equals": "end"}}})
    assert assertion.config.where == {}
    assert assertion.config.match == "any"
    with pytest.raises(ValidationError):
        EventConditionConfig(where={})


@pytest.mark.parametrize(
    "predicates",
    [
        {"exists": True},
        {"exists": False},
        {"equals": None},
        {"contains": None},
        {"non_null": False},
        {"non_empty": False},
        {"type": "null"},
        {"exists": True, "equals": None},
    ],
)
def test_condition_round_trip_preserves_only_explicit_predicates(predicates):
    from xeval.domain.rules import Condition

    condition = Condition.model_validate(predicates)
    assert condition.model_dump(mode="json") == predicates
    restored = Condition.model_validate_json(condition.model_dump_json())
    assert restored.model_fields_set == condition.model_fields_set
    assert restored.model_dump() == predicates
    nested = EventAssertion(kind="event", config={"require": {"output": predicates}})
    restored_assertion = EventAssertion.model_validate_json(nested.model_dump_json())
    assert restored_assertion.config.require["output"].model_fields_set == set(predicates)
