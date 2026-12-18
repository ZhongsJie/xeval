"""Workstation session creation and conversation isolation contracts."""

import json

import httpx
import pytest
from pydantic import SecretStr

from xeval.adapters.base import AdapterError, SessionContext
from xeval.adapters.workstation import WorkstationAdapter
from xeval.config.agent import ConnectionConfig


@pytest.mark.asyncio
@pytest.mark.parametrize("data", [{}, {"sessionId": ""}, {"sessionId": None}])
async def test_workstation_missing_session_is_not_retried(data):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Return acceptance without the session required for event subscription."""
        requests.append(request)
        return httpx.Response(200, json={"returnCode": "SUC0000", "data": data})

    config = ConnectionConfig(
        base_url="http://agent", token=SecretStr("t"), adapter="xagent-workstation"
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = WorkstationAdapter(config, client)
        assert (await adapter.open_session()).session_id is None
        with pytest.raises(AdapterError, match="sessionId"):
            await adapter.submit(SessionContext(), "prompt")
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_workstation_retains_conversation_per_returned_session():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Return independent session and conversation pairs for deferred starts."""
        body = json.loads(request.content)
        bodies.append(body)
        session = body["sessionId"] or f"s{len(bodies)}"
        return httpx.Response(
            200,
            json={
                "returnCode": "SUC0000",
                "data": {"sessionId": session, "conversationId": "c-" + session},
            },
        )

    config = ConnectionConfig(
        base_url="http://agent", token=SecretStr("t"), adapter="xagent-workstation"
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = WorkstationAdapter(config, client)
        first = (await adapter.submit(SessionContext(), "one")).session_id
        second = (await adapter.submit(SessionContext(), "two")).session_id
        await adapter.submit(SessionContext(session_id=first), "follow-up one")
        await adapter.submit(SessionContext(session_id=second), "follow-up two")
    assert bodies[2]["data"]["conversationId"] == "c-s1"
    assert bodies[3]["data"]["conversationId"] == "c-s2"
