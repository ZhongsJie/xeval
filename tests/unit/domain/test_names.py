import pytest
from pydantic import ValidationError

from xeval.domain.events import Event
from xeval.domain.rules import TextAssertion, ToolCalled
from xeval.domain.tasks import Task
from xeval.evaluation.assertions import evaluate


def test_tool_and_assertion_name_are_independent():
    rule = ToolCalled(
        kind="tool_called", name="Directory tool is invoked", config={"tool": "oa-search"}
    )
    events = [Event(kind="tool_call", evidence_id="e1", tool_name="oa-search")]
    result = evaluate(rule, [], events, complete=True)
    assert result.status == "passed"
    assert result.name == "Directory tool is invoked"
    assert "oa-search" in result.reason
    with pytest.raises(ValidationError, match="tool"):
        ToolCalled(kind="tool_called", name="oa-search")


def test_same_assertion_kind_keeps_distinct_names():
    task = Task(
        id="id",
        name="Display title",
        input={"turns": [{"prompt": "hello"}]},
        graders=[
            {
                "id": "default",
                "type": "code",
                "assertions": [
                    {
                        "kind": "event",
                        "name": "Source exists",
                        "config": {"require": {"from": {"exists": True}}},
                    },
                    {
                        "kind": "event",
                        "name": "Target exists",
                        "config": {"require": {"to": {"exists": True}}},
                    },
                ],
            }
        ],
    )
    assert task.id == "id"
    assert [evaluate(rule, [], [], complete=True).name for rule in task.graders[0].assertions] == [
        "Source exists",
        "Target exists",
    ]


def test_missing_names_remain_valid_and_blank_names_are_rejected():
    assert Task(id="id", input={"turns": [{"prompt": "hello"}]}).name is None
    assert TextAssertion(kind="text", config={"contains": "hello"}).name is None
    with pytest.raises(ValidationError):
        TextAssertion(kind="text", name="  ", config={"contains": "hello"})
