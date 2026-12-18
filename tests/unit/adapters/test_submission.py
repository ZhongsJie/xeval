"""Verify explicit acceptance uncertainty and cleanup without hidden resubmits."""

import json

import httpx
import pytest
from pydantic import SecretStr

from xeval.adapters.workstation import WorkstationAdapter
from xeval.adapters.xagent import XAgentAdapter
from xeval.config.agent import ConnectionConfig
from xeval.domain.tasks import Task
from xeval.execution.lifecycle import capture_trial


@pytest.mark.parametrize("deferred", [False, True])
@pytest.mark.parametrize(
    "failure,acceptance",
    [
        ("rejected", "rejected"),
        ("timeout", "unknown"),
        ("server", "unknown"),
        ("invalid", "unknown"),
    ],
)
async def test_submission_failure_records_acceptance_and_stops_only_known_session(
    tmp_path, deferred, failure, acceptance
):
    inputs, stops = [], []

    def handler(request: httpx.Request) -> httpx.Response:
        """Fail user input once while accepting allocation and any known-session stop."""
        if request.url.path.endswith("sessionId"):
            return httpx.Response(200, json={"success": True, "data": {"sessionId": "known"}})
        payload = json.loads(request.content)
        if payload["type"] == "stopSession":
            stops.append(payload["sessionId"])
            return httpx.Response(200, json={"success": True})
        inputs.append(payload)
        if failure == "timeout":
            raise httpx.ReadTimeout("private failure")
        if failure == "server":
            return httpx.Response(503)
        if failure == "invalid":
            return httpx.Response(200, text="not JSON")
        return httpx.Response(200, json={"success": False})

    config = ConnectionConfig(
        base_url="http://agent.test",
        token=SecretStr("token"),
        adapter="xagent-workstation" if deferred else "xagent",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = WorkstationAdapter(config, client) if deferred else XAgentAdapter(config, client)
        result = await capture_trial(
            Task(id="submit", input={"turns": [{"prompt": "Test"}]}), 1, adapter, config, tmp_path
        )
    assert result.execution_status == "error"
    assert result.submission_acceptance == acceptance
    assert len(inputs) == 1
    assert stops == ([] if deferred else ["known"])


@pytest.mark.parametrize("status", [200, 400, 503])
async def test_failed_response_includes_diagnostics_without_credentials(status, caplog):
    def handler(request: httpx.Request) -> httpx.Response:
        """Return a rejected envelope with diagnostic and credential fields."""
        return httpx.Response(
            status,
            json={
                "success": False,
                "message": "Queue unavailable",
                "requestId": "request-123",
                "password": "private-password",
                "echo": "configured-credential",
            },
        )

    config = ConnectionConfig(
        base_url="http://agent.test", token=SecretStr("configured-credential")
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = XAgentAdapter(config, client)
        from xeval.adapters.base import SubmissionError

        with pytest.raises(SubmissionError) as caught:
            await adapter._submit_post("http://agent.test/send", {})
    for text in (str(caught.value), caplog.text):
        assert f"HTTP status={status}" in text
        assert "Queue unavailable" in text
        assert "request-123" in text
        assert "private-password" not in text
        assert "configured-credential" not in text
