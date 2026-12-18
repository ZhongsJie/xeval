import json

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from xeval.adapters.xagent import XAgentAdapter
from xeval.application.service import run_evaluation
from xeval.config.agent import ConnectionConfig
from xeval.domain.tasks import BatchOptions, InteractionRule, Task


@pytest.mark.parametrize(
    "event,response",
    [
        ("approvalRequest", {"decision": "yes"}),
        ("approvalRequest", {"decision": "allow", "interactionId": "override"}),
        ("confirm", {"answers": "yes"}),
        ("confirm", {"answer": "yes", "answers": {}}),
        ("pendingTool", {"result": "wrong-field"}),
    ],
)
def test_invalid_interaction_rules_fail_before_execution(event, response):
    with pytest.raises(ValidationError):
        InteractionRule(event_type=event, response=response)


@pytest.mark.asyncio
async def test_configured_answers_approvals_and_pending_tool_are_correlated_and_audited(tmp_path):
    posts = []
    events = [
        {"type": "confirm", "questionId": "dynamic-q", "eventId": "1"},
        {"type": "confirm", "questionId": "dynamic-q", "eventId": "2"},
        {
            "type": "approvalRequest",
            "interactionId": "approval-1",
            "approvalType": "command",
            "options": [{"optionId": "allow"}, {"optionId": "deny"}],
            "eventId": "3",
        },
        {"type": "pendingTool", "toolName": "input-tool", "toolUseId": "tool-1", "eventId": "4"},
        {"type": "approvalRequest", "active": False, "eventId": "5"},
        {"type": "end", "eventId": "6"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        """Simulate wire events with dynamic correlation IDs and repeated questions."""
        if request.url.path.endswith("sessionId"):
            return httpx.Response(200, json={"returnCode": "SUC0000", "data": {"sessionId": "s"}})
        if request.method == "POST":
            posts.append(json.loads(request.content))
            return httpx.Response(200, json={"success": True})
        return httpx.Response(200, text="".join("data: " + json.dumps(e) + "\n\n" for e in events))

    task = Task(
        id="interactive",
        input={"turns": [{"prompt": "test"}]},
        interactions=[
            {"event_type": "confirm", "response": {"answer": "staging"}},
            {
                "event_type": "approvalRequest",
                "where": {"input.approval_type": {"equals": "command"}},
                "response": {"decision": "allow"},
            },
            {
                "event_type": "pendingTool",
                "where": {"tool_name": {"equals": "input-tool"}},
                "response": {"toolResult": "explicit result"},
            },
        ],
    )
    config = ConnectionConfig(base_url="http://agent.test", token=SecretStr("token"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = XAgentAdapter(config, client)
        summary = await run_evaluation([task], BatchOptions(), config, tmp_path, lambda _: adapter)
    responses = posts[1:]
    assert [p["type"] for p in responses] == [
        "userAnswerQuestion",
        "resolveApproval",
        "resolvePending",
    ]
    assert responses[0]["data"] == {"questionId": "dynamic-q", "answers": {"dynamic-q": "staging"}}
    assert responses[1]["data"]["interactionId"] == "approval-1"
    assert responses[1]["data"]["decision"] == "allow"
    assert responses[1]["data"]["clientRequestId"]
    assert responses[2]["toolUseId"] == "tool-1"
    assert responses[2]["data"] == {"toolResult": "explicit result"}
    assert summary["trials"][0]["execution_status"] == "completed"
    path = tmp_path / summary["directory"] / summary["trials"][0]["trial_id"] / "interactions.jsonl"
    actions = [json.loads(line) for line in path.read_text().splitlines()]
    assert [a["status"] for a in actions] == ["requested", "submitted"] * 3
    assert all(a["evidence_id"] for a in actions)


@pytest.mark.parametrize(
    "definition",
    [
        {"event_type": "confirm", "action": "stop", "response": {"answer": "yes"}},
        {"event_type": "approvalRequest", "action": "stop"},
        {"event_type": "pendingTool", "action": "stop"},
        {"event_type": "confirm", "action": "respond"},
        {"event_type": "confirm", "action": "unknown"},
    ],
)
def test_interaction_actions_are_not_part_of_response_configuration(definition):
    with pytest.raises(ValidationError):
        InteractionRule.model_validate(definition)


@pytest.mark.asyncio
@pytest.mark.parametrize("observed_tool", [True, False])
@pytest.mark.parametrize("stop_behavior", ["success", "failure", "cancelled"])
async def test_confirm_stop_grades_prefix_preserves_evidence_and_controls_only_trial(
    tmp_path, observed_tool, stop_behavior
):
    import asyncio

    posts, streams = [], []
    next_session = 0

    def handler(request: httpx.Request) -> httpx.Response:
        """Emit confirm before a terminal event and record stop-only requests."""
        nonlocal next_session
        if request.url.path.endswith("sessionId"):
            next_session += 1
            return httpx.Response(
                200, json={"success": True, "data": {"sessionId": str(next_session)}}
            )
        if request.method == "POST":
            payload = json.loads(request.content)
            posts.append(payload)
            if payload["type"] == "stopSession":
                if stop_behavior == "failure":
                    return httpx.Response(500)
                if stop_behavior == "cancelled":
                    raise asyncio.CancelledError()
            return httpx.Response(200, json={"success": True})
        streams.append(request.url.path)
        events = (
            [{"type": "toolUsed", "tool": "search", "eventId": "tool"}] if observed_tool else []
        )
        events += [
            {"type": "confirm", "questionId": "question", "eventId": "confirm"},
            {"type": "chat", "content": "Must not be consumed", "eventId": "late"},
            {"type": "end", "eventId": "end"},
        ]
        return httpx.Response(200, text="".join("data: " + json.dumps(e) + "\n\n" for e in events))

    task = Task(
        id="checkpoint",
        input={"turns": [{"prompt": "test"}]},
        graders=[
            {
                "id": "default",
                "type": "code",
                "assertions": [
                    {"kind": "tool_called", "config": {"tool": "search"}},
                    {
                        "kind": "event",
                        "config": {
                            "where": {"kind": {"equals": "interaction"}},
                            "require": {"interaction_type": {"equals": "confirm"}},
                        },
                    },
                ],
            }
        ],
        stop_conditions=[
            {
                "id": "confirm-observed",
                "name": "Confirmation observed",
                "kind": "event",
                "config": {
                    "where": {
                        "kind": {"equals": "interaction"},
                        "interaction_type": {"equals": "confirm"},
                    },
                },
            }
        ],
    )
    # Persisting a condition must preserve its event selection without reply data.
    task = Task.model_validate(task.model_dump(exclude_unset=True))
    config = ConnectionConfig(base_url="http://agent.test", token=SecretStr("token"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = XAgentAdapter(config, client)
        summary = await run_evaluation(
            [task], BatchOptions(repeat=2), config, tmp_path, lambda _: adapter
        )
    assert all(post["type"] in {"userInput", "stopSession"} for post in posts)
    assert len(streams) == (1 if stop_behavior == "cancelled" else 2)
    for trial in summary["trials"]:
        assert trial["termination_reason"] == "condition_stop"
        expected_execution = {
            "success": "completed",
            "failure": "completed",
            "cancelled": "cancelled",
        }[stop_behavior]
        assert trial["execution_status"] == expected_execution
        if stop_behavior == "cancelled":
            expected_grade = "indeterminate"
        else:
            expected_grade = "passed" if observed_tool else "failed"
        assert trial["evaluation_status"] == expected_grade
        directory = tmp_path / summary["directory"] / trial["trial_id"]
        transcript = json.loads((directory / "transcript.json").read_text())
        assert transcript["terminal_observed"] is False
        assert transcript["termination_reason"] == "condition_stop"
        assert transcript["events"][-1]["kind"] == "interaction"
        assert all(event["kind"] != "end" for event in transcript["events"])
        evidence = (directory / "evidence.jsonl").read_text()
        assert "confirm" in evidence and "Must not be consumed" not in evidence
        actions = [
            json.loads(line) for line in (directory / "stops.jsonl").read_text().splitlines()
        ]
        assert actions[0]["condition_id"] == "confirm-observed"
        assert actions[0]["evidence_id"]
        assert not (directory / "interactions.jsonl").exists()
        assert (
            actions[-1]["status"]
            == {"success": "submitted", "failure": "failed", "cancelled": "cancelled"}[
                stop_behavior
            ]
        )
    assert summary["passed"] == (2 if observed_tool and stop_behavior != "cancelled" else 0)
