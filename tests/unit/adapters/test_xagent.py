import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from xeval.adapters.base import AdapterError, SessionContext
from xeval.adapters.sse import frames
from xeval.adapters.workstation import WorkstationAdapter
from xeval.adapters.xagent import XAgentAdapter
from xeval.application.service import run_evaluation
from xeval.config.agent import ConnectionConfig
from xeval.domain.events import Evidence
from xeval.domain.tasks import BatchOptions, Task
from xeval.storage.evidence import EvidenceWriter


class Chunks(httpx.AsyncByteStream):
    """A deterministic response stream preserving explicitly supplied chunks."""

    def __init__(self, chunks: list[bytes]) -> None:
        """Store response chunks for one iteration."""
        self.chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        """Yield the response chunks without network I/O."""
        for chunk in self.chunks:
            yield chunk


def _config() -> ConnectionConfig:
    """Build isolated Agent settings with a nonproduction test token."""
    return ConnectionConfig(base_url="http://agent", token=SecretStr("secret"))


@pytest.mark.asyncio
@pytest.mark.parametrize("adapter_type", [XAgentAdapter, WorkstationAdapter])
async def test_multiturn_reuses_session_cursor_and_ignores_replayed_end(tmp_path, adapter_type):
    sends = []
    subscriptions = []
    allocations = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Replay the prior terminal before the second turn's actual response."""
        if request.method == "POST":
            body = json.loads(request.content)
            if request.url.path.endswith("sessionId"):
                allocations.append(body)
            else:
                assert body["type"] == "userInput"
                assert len(subscriptions) == len(sends)
                if sends:
                    assert body["sessionId"] == "session"
                    if adapter_type is WorkstationAdapter:
                        assert body["data"]["conversationId"] == "conversation"
                sends.append(body)
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {"sessionId": "session", "conversationId": "conversation"},
                },
            )
        subscriptions.append(request)
        assert len(sends) == len(subscriptions)
        if len(subscriptions) == 1:
            assert "Last-Event-ID" not in request.headers
            content = 'data: {"type":"end","eventId":"end-one","usage":{"total_tokens":3}}\n\n'
        else:
            assert request.headers["Last-Event-ID"] == "end-one"
            content = (
                'data: {"type":"end","eventId":"end-one","usage":{"total_tokens":3}}\n\n'
                'data: {"type":"chat","eventId":"answer-two","content":"second answer"}\n\n'
                'data: {"type":"end","eventId":"end-two","usage":{"total_tokens":5}}\n\n'
            )
        return httpx.Response(200, stream=Chunks([content.encode()]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = adapter_type(_config(), client, reconnects=0)
        summary = await run_evaluation(
            [
                Task(
                    id="conversation",
                    input={"turns": [{"prompt": "first"}, {"prompt": "follow-up"}]},
                    graders=[
                        {
                            "id": "default",
                            "type": "code",
                            "assertions": [
                                {"kind": "text", "config": {"contains": "second answer"}}
                            ],
                        }
                    ],
                )
            ],
            BatchOptions(),
            _config(),
            tmp_path,
            lambda _: adapter,
        )
    trial = summary["trials"][0]
    assert trial["execution_status"] == "completed" and summary["passed"] == 1
    assert len(sends) == len(subscriptions) == 2
    assert len(allocations) == (1 if adapter_type is XAgentAdapter else 0)
    assert trial["token_usage"]["total_tokens"] == 8
    directory = tmp_path / summary["directory"] / trial["trial_id"]
    evidence = [
        json.loads(line) for line in (directory / "evidence.jsonl").read_text().splitlines()
    ]
    events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
    assert len(evidence) == 4
    assert [event["event_id"] for event in events] == ["end-one", "answer-two", "end-two"]
    assert [event["turn_index"] for event in events] == [1, 2, 2]


@pytest.mark.asyncio
async def test_frame_chunks_preserve_crlf_and_incomplete_tail():
    async def chunks() -> AsyncIterator[str]:
        """Split frames across CRLF boundaries and leave an incomplete tail."""
        for part in ["data: a\r", "\n\r", "\ndata: b\n\ndata: tail"]:
            yield part

    assert [raw async for raw in frames(chunks())] == [
        "data: a\r\n\r\n",
        "data: b\n\n",
        "data: tail",
    ]


@pytest.mark.asyncio
async def test_reconnect_uses_json_cursor_and_keeps_duplicate_evidence(tmp_path):
    calls = []
    connections = 0

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve replay and resume frames while checking the HTTP wire contract."""
        nonlocal connections
        calls.append(request)
        assert request.headers["id-token"] == "secret"
        if request.method == "POST":
            body = json.loads(request.content)
            if request.url.path.endswith("sessionId"):
                assert body == {}
                return httpx.Response(
                    200, json={"returnCode": "SUC0000", "data": {"sessionId": "s"}}
                )
            assert body["type"] == "userInput"
            assert body["data"]["contents"] == [{"type": "text", "value": "张三"}]
            return httpx.Response(200, json={"returnCode": "SUC0000", "data": {"sessionId": "s"}})
        connections += 1
        if connections == 1:
            return httpx.Response(
                200,
                stream=Chunks(
                    [
                        b'data: {"type":"end"}\n\n',
                        b'data: {"eventId":"a","type":"toolUsed",'
                        b'"tool":"oa-search","toolUseId":"c"}\n\n',
                        b"data: broken\n\n",
                    ]
                ),
            )
        assert request.headers["Last-Event-ID"] == "a"
        return httpx.Response(
            200,
            stream=Chunks(
                [
                    b'data: {"eventId":"a","type":"toolUsed",'
                    b'"tool":"oa-search","toolUseId":"c"}\n\n',
                    b'data: {"eventId":"b","type":"end"}\n\n',
                ]
            ),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = XAgentAdapter(_config(), client, reconnect_delay=0)
        session = (await adapter.open_session()).session_id
        await adapter.submit(SessionContext(session_id=session), "张三")
        writer = EvidenceWriter(tmp_path / "trial")
        collected = []
        normalized = []
        async for evidence in adapter.stream(session):
            writer.append_evidence(evidence)
            collected.append(evidence)
            for event in adapter.normalize(evidence, session):
                normalized.append(event)
                writer.append_event(event)
        writer.close()
    assert len(collected) == 5
    assert collected[2].parse_error
    assert [event.kind for event in normalized] == ["tool_call", "end"]
    assert len([request for request in calls if request.method == "POST"]) == 2
    stored = [
        json.loads(line) for line in (tmp_path / "trial/evidence.jsonl").read_text().splitlines()
    ]
    assert [item["raw"] for item in stored] == [item.raw for item in collected]


@pytest.mark.asyncio
async def test_business_error_and_invalid_cursor_are_not_retried():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Return business rejection or HTTP failure while tracking retries."""
        requests.append(request)
        if request.method == "POST":
            return httpx.Response(200, json={"returnCode": "ERR0004"})
        return httpx.Response(400)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = XAgentAdapter(_config(), client, reconnect_delay=0)
        with pytest.raises(AdapterError, match="rejected"):
            await adapter.submit(SessionContext(session_id="s"), "prompt")
        with pytest.raises(AdapterError, match="HTTP 400"):
            _ = [item async for item in adapter.stream("s")]
    assert len(requests) == 2


@pytest.mark.asyncio
async def test_missing_error_is_not_invented_success_and_interactions_correlate():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Accept responses and retain request payloads for correlation checks."""
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"success": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = XAgentAdapter(_config(), client)
        evidence = adapter._parse(
            'data: {"type":"toolResult","toolName":"Skill","output":"failed"}\n\n'
        )
        assert adapter.normalize(evidence, "s")[0].status == "unknown"
        evidence = adapter._parse('data: {"type":"approvalRequest","active":false}\n\n')
        assert adapter.normalize(evidence, "s") == []
        await adapter.respond(
            "s",
            adapter.normalize(
                Evidence(id="request", raw="fixture", data={"type": "confirm", "questionId": "q"}),
                "s",
            )[0],
            {"answers": {"q": "yes"}},
        )
        await adapter.respond(
            "s",
            adapter.normalize(
                Evidence(
                    id="request", raw="fixture", data={"type": "pendingTool", "toolUseId": "c"}
                ),
                "s",
            )[0],
            {"toolResult": "answer"},
        )
        with pytest.raises(AdapterError):
            await adapter.respond(
                "s",
                adapter.normalize(
                    Evidence(
                        id="request",
                        raw="fixture",
                        data={
                            "type": "approvalRequest",
                            "interactionId": "i",
                            "options": [{"optionId": "deny"}],
                        },
                    ),
                    "s",
                )[0],
                {"decision": "allow"},
            )
    assert requests[0]["data"]["questionId"] == "q"
    assert requests[1]["toolUseId"] == "c"


@pytest.mark.asyncio
async def test_truncated_end_is_evidence_not_completion():
    def handler(request: httpx.Request) -> httpx.Response:
        """End the stream with an unterminated terminal frame."""
        return httpx.Response(200, stream=Chunks([b'data: {"type":"end","eventId":"tail"}']))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = XAgentAdapter(_config(), client, reconnects=0)
        captured = []
        with pytest.raises(AdapterError, match="retries exhausted"):
            async for item in adapter.stream("s"):
                captured.append(item)
        assert captured[0].parse_error == "incomplete SSE frame"
        assert adapter.normalize(captured[0], "s") == []


@pytest.mark.asyncio
async def test_approval_and_stop_payloads():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Record approval and stop payloads while accepting each request."""
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"success": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = XAgentAdapter(_config(), client)
        await adapter.respond(
            "s",
            adapter.normalize(
                Evidence(
                    id="request",
                    raw="fixture",
                    data={
                        "type": "approvalRequest",
                        "interactionId": "i",
                        "options": [{"optionId": "deny"}],
                    },
                ),
                "s",
            )[0],
            {"decision": "deny"},
        )
        await adapter.stop("s")
    assert requests[0]["type"] == "resolveApproval"
    assert requests[0]["data"]["interactionId"] == "i"
    assert requests[0]["data"]["clientRequestId"]
    assert requests[1] == {"type": "stopSession", "sessionId": "s"}


@pytest.mark.asyncio
@pytest.mark.parametrize("use_environment_proxy", [False, True])
async def test_owned_client_respects_environment_proxy_setting(monkeypatch, use_environment_proxy):
    import xeval.adapters.http as module

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    constructor = httpx.AsyncClient
    settings = []

    def capture(**kwargs: Any) -> httpx.AsyncClient:
        """Record actual client options without making network requests."""
        settings.append(kwargs)
        return constructor(**kwargs)

    monkeypatch.setattr(module.httpx, "AsyncClient", capture)
    config = _config()
    config.use_environment_proxy = use_environment_proxy
    adapter = XAgentAdapter(config)
    try:
        assert settings[0].get("trust_env") is use_environment_proxy
        assert adapter._client.timeout.read == 60
    finally:
        await adapter.aclose()


@pytest.mark.asyncio
async def test_workstation_endpoints_and_message_only_headers():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Capture each endpoint without connecting to a workstation service."""
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, stream=Chunks([b'data: {"type":"end","eventId":"1"}\n\n']))
        return httpx.Response(200, json={"success": True, "data": {"sessionId": "fresh"}})

    config = ConnectionConfig(
        base_url="https://workstation",
        token=SecretStr("primary"),
        session_url="https://workstation/service/sessionId",
        send_messages_url="https://workstation/service_api/api/v1/workstationMng/sendMessages",
        stream_events_url="https://workstation/stream_events_api/api/v1/workstationMng/sessions/{sessionId}/streamEvents",
        origin="x-web-workstation",
        send_data={"sessionParams": {"xReasoningEffort": "on"}, "skillNames": []},
        send_headers={
            "agent-id": SecretStr("x-default"),
            "oac-id-token": SecretStr("extra-secret"),
        },
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = XAgentAdapter(config, client)
        session = (await adapter.open_session()).session_id
        await adapter.submit(SessionContext(session_id=session), "hello")
        await adapter.stop(session)
        await adapter.respond(
            session,
            adapter.normalize(
                Evidence(
                    id="request", raw="fixture", data={"type": "pendingTool", "toolUseId": "t"}
                ),
                "s",
            )[0],
            {"toolResult": "ok"},
        )
        assert len([item async for item in adapter.stream(session)]) == 1
    assert seen[0].url.path == "/service/sessionId"
    assert (
        seen[-1].url.path == "/stream_events_api/api/v1/workstationMng/sessions/fresh/streamEvents"
    )
    assert all(r.headers["id-token"] == "primary" for r in seen)
    assert "oac-id-token" not in seen[0].headers
    assert "oac-id-token" not in seen[-1].headers
    for request in seen[1:4]:
        assert request.url.path == "/service_api/api/v1/workstationMng/sendMessages"
        assert request.headers["oac-id-token"] == "extra-secret"
    body = json.loads(seen[1].content)
    assert body["origin"] == "x-web-workstation"
    assert body["data"]["sessionParams"] == {"xReasoningEffort": "on"}
    assert body["data"]["contents"] == [{"type": "text", "value": "hello"}]
    assert body["data"]["feUserInputMessageId"]
    assert "sessionParams" not in json.loads(seen[3].content)["data"]
    assert config.send_data == {"sessionParams": {"xReasoningEffort": "on"}, "skillNames": []}
    assert "extra-secret" not in repr(config)
    assert "extra-secret" not in json.dumps(config.snapshot())
