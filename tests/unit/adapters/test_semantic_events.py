"""Replay representative SSE vocabulary without contacting an Agent or model."""

import json
from unittest.mock import Mock

import httpx
import pytest
from pydantic import SecretStr

from xeval.adapters.workstation import WorkstationAdapter
from xeval.adapters.xagent import XAgentAdapter
from xeval.config.agent import ConnectionConfig
from xeval.domain.events import Event, Evidence
from xeval.domain.tasks import Task
from xeval.evaluation.observations import build_evaluation_record
from xeval.evaluation.output import observed_output
from xeval.evaluation.template_engine import prepare_evaluation


def _task() -> Task:
    """Request a transcript-based score to verify exactly what reaches the model."""
    return Task(
        id="person",
        input={"turns": [{"prompt": "李伟"}]},
        graders=[
            {
                "id": "quality",
                "type": "llm",
                "rubric": "Check tool selection and the answer.",
                "include": ["input", "output", "transcript"],
            }
        ],
    )


@pytest.mark.parametrize("adapter_type", [XAgentAdapter, WorkstationAdapter])
def test_full_sse_snapshots_supply_compact_correlated_model_observations(adapter_type):
    config = ConnectionConfig(base_url="http://agent.test", token=SecretStr("test"))
    adapter = adapter_type(config, Mock(spec=httpx.AsyncClient))
    payloads = [
        {
            "type": "userInput",
            "data": {
                "contents": [{"type": "text", "value": "李伟"}],
                "envs": {"TOKEN": "never-forward"},
            },
        },
        {"type": "thinkingDelta", "text": "thinking-fragment-only"},
        {"type": "thinking", "content": "Search the directory."},
        {"type": "streamStart", "blockType": "text"},
        {"type": "textDelta", "text": "text-fragment-only"},
        {"type": "chat", "content": "Searching.", "agent": "assistant"},
        {"type": "streamEnd"},
        {"type": "planUpdate", "tasks": [{"title": "Search", "status": "doing"}]},
        {
            "type": "toolUsed",
            "tool": "oa-search",
            "toolUseId": "lookup",
            "input": {"keyword": "李伟", "type": "user"},
        },
        {"type": "toolOutputDelta", "toolUseId": "lookup", "text": "tool-fragment-only"},
        {
            "type": "toolResult",
            "toolName": "oa-search",
            "toolUseId": "lookup",
            "output": "李伟｜liwei",
        },
        {"type": "chat", "content": "Found 李伟: liwei."},
        {"type": "subagentUserText", "content": "Check facts", "parentToolUseId": "delegate"},
        {"type": "subagentThinking", "content": "Verify result.", "parentToolUseId": "delegate"},
        {
            "type": "subagentPlanUpdate",
            "tasks": [{"title": "Verify", "status": "done"}],
            "parentToolUseId": "delegate",
        },
        {
            "type": "subagentToolUsed",
            "tool": "verify",
            "toolUseId": "child",
            "parentToolUseId": "delegate",
            "input": {"name": "李伟"},
        },
        {
            "type": "subagentToolResult",
            "toolName": "verify",
            "toolUseId": "child",
            "parentToolUseId": "delegate",
            "output": "Verified",
        },
        {"type": "subagentChat", "content": "Child response", "parentToolUseId": "delegate"},
        {"type": "end", "usage": {"input_tokens": 20, "output_tokens": 5}},
    ]
    events = []
    for index, payload in enumerate(payloads):
        payload["eventId"] = f"event-{index}"
        evidence = adapter._parse(f"data: {json.dumps(payload)}\n\n")
        events.extend(adapter.normalize(evidence, "session"))
        assert adapter.normalize(evidence, "session") == []
    record = build_evaluation_record(_task(), events, {"terminal_observed": True})
    assert record.output == "Found 李伟: liwei."
    assert record.plan == ["Search"]
    assert all(step.message_format == "snapshot" for step in record.transcript)
    tool_steps = [step for step in record.steps if step.call_id == "lookup"]
    assert [step.kind for step in tool_steps] == ["tool_call", "tool_result"]
    assert tool_steps[0].input == {"keyword": "李伟", "type": "user"}
    assert tool_steps[1].output == "李伟｜liwei"
    child_steps = [step for step in record.transcript if step.scope == "subagent"]
    assert len(child_steps) == 6
    assert all(step.parent_call_id == "delegate" for step in child_steps)
    assert child_steps[0].message_role == "user"
    assert record.transcript[0].kind == "reasoning"
    assert record.transcript[0].output == "Search the directory."
    plan = next(step for step in record.steps if step.kind == "plan")
    assert plan.plan_statuses == ["doing"]
    assert events[-1].token_usage.total_tokens == 25
    request = prepare_evaluation(_task().graders[0], record)
    for excluded in ["fragment-only", "never-forward", "envs", "eventId"]:
        assert excluded not in request.user_prompt
    assert "oa-search" in request.user_prompt
    assert observed_output([event.model_dump() for event in events]) == record.output


@pytest.mark.parametrize(
    "kind",
    [
        "contextCompose",
        "liveStatus",
        "clearBoundary",
        "compactBoundary",
        "thinkingStart",
        "thinkingDelta",
        "thinkingEnd",
        "streamStart",
        "streamEnd",
        "toolOutputDelta",
        "hook",
        "memoryPrefetch",
        "memoryOperation",
        "cost",
        "streamClosed",
        "ping",
        "unknownFutureType",
    ],
)
def test_protocol_and_incremental_notices_do_not_become_semantic_facts(kind):
    adapter = XAgentAdapter(
        ConnectionConfig(base_url="http://agent.test", token=SecretStr("test")),
        Mock(spec=httpx.AsyncClient),
    )
    evidence = adapter._parse(f'data: {{"type":"{kind}","eventId":"notice"}}\n\n')
    assert adapter.normalize(evidence, "session") == []


def test_capture_timestamps_flow_from_evidence_into_normalized_events():
    adapter = XAgentAdapter(
        ConnectionConfig(base_url="http://agent.test", token=SecretStr("test")),
        Mock(spec=httpx.AsyncClient),
    )
    evidence = adapter._parse('data: {"type":"chat","content":"hi","eventId":"m1"}\n\n')
    assert isinstance(evidence.captured_at, float) and evidence.captured_at > 0
    assert isinstance(evidence.captured_monotonic, float) and evidence.captured_monotonic > 0
    (event,) = adapter.normalize(evidence, "session")
    assert event.captured_at == evidence.captured_at
    assert event.captured_monotonic == evidence.captured_monotonic


def test_persisted_evidence_without_timestamps_still_validates():
    record = Evidence.model_validate(
        {"schema_version": 1, "id": "old", "raw": "frame", "data": None}
    )
    assert record.captured_at is None
    assert record.captured_monotonic is None


def test_partial_delta_only_output_is_not_sent_to_evaluation_model():
    events = [
        Event(kind="message", evidence_id="fragment", message_format="delta", output="partial")
    ]
    record = build_evaluation_record(_task(), events, {})
    assert record.output == ""
    assert record.transcript == []


def test_empty_root_plan_snapshot_clears_old_plan_without_using_child_plan():
    events = [
        Event(kind="plan", evidence_id="old", plan_steps=["Old"]),
        Event(kind="plan", evidence_id="cleared"),
        Event(kind="plan", evidence_id="child", scope="subagent", plan_steps=["Child"]),
    ]
    assert build_evaluation_record(_task(), events, {}).plan == []
