"""Adapter selection and protocol isolation at the batch connection boundary."""

import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from xeval.adapters.base import SessionContext
from xeval.adapters.factory import create_adapter
from xeval.adapters.workstation import WorkstationAdapter
from xeval.adapters.xagent import XAgentAdapter
from xeval.config.agent import ConnectionConfig


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind, adapter_type", [("xagent", XAgentAdapter), ("xagent-workstation", WorkstationAdapter)]
)
async def test_selected_adapter_keeps_its_session_and_endpoint_protocol(
    monkeypatch, kind, adapter_type
):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Distinguish direct allocation from workstation send-time creation."""
        requests.append(request)
        if request.url.path.endswith("/sessionId"):
            return httpx.Response(200, json={"success": True, "data": {"sessionId": "allocated"}})
        if request.method == "GET":
            return httpx.Response(200, text='data: {"type":"end","eventId":"end"}\n\n')
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {"sessionId": "accepted", "conversationId": "conversation"},
            },
        )

    original = httpx.AsyncClient

    def client(**kwargs: Any) -> httpx.AsyncClient:
        """Inject only transport while keeping client ownership under test."""
        return original(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr("xeval.adapters.http.httpx.AsyncClient", client)
    adapter = create_adapter(
        ConnectionConfig(base_url="http://agent", token=SecretStr("t"), adapter=kind)
    )
    assert type(adapter) is adapter_type
    try:
        initial = (await adapter.open_session()).session_id
        session = (await adapter.submit(SessionContext(session_id=initial), "prompt")).session_id
        assert len([record async for record in adapter.stream(session)]) == 1
        await adapter.stop(session)
        if kind == "xagent":
            assert initial == session == "allocated"
            assert requests[0].url.path == "/v1/agent/chat/sessionId"
            body = json.loads(requests[1].content)
            assert "sessionId" not in body["data"]
            assert "conversationId" not in body["data"]
            assert all("/workstationMng/" not in r.url.path for r in requests)
        else:
            assert initial is None
            assert session == "accepted"
            assert requests[0].url.path == "/service_api/api/v1/workstationMng/sendMessages"
            body = json.loads(requests[0].content)
            assert body["sessionId"] == body["data"]["sessionId"] == ""
            assert (
                requests[1].url.path
                == "/stream_events_api/api/v1/workstationMng/sessions/accepted/streamEvents"
            )
            assert json.loads(requests[-1].content)["sessionId"] == "accepted"
            assert not any(r.url.path.endswith("/sessionId") for r in requests)
    finally:
        await adapter.aclose()
