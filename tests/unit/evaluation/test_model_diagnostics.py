"""Exercise actionable model errors at the actual HTTP assessment seam."""

import errno
import socket
import ssl

import httpx
import pytest
from pydantic import SecretStr

from tests.grading_helpers import grade_task
from xeval.config.evaluation_model import EvaluationModelConfig
from xeval.domain.events import Event
from xeval.domain.tasks import Task
from xeval.evaluation.model_client import ChatCompletionsEvaluator


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cause,expected,hint",
    [
        (socket.gaierror(socket.EAI_NONAME, "private-secret"), "DNS", "evaluation_model.base_url"),
        (ConnectionRefusedError(errno.ECONNREFUSED, "private-secret"), "refused", "port"),
        (ConnectionResetError(errno.ECONNRESET, "private-secret"), "reset", "health"),
        (ssl.SSLError(1, "private-secret"), "TLS handshake", "HTTPS scheme"),
        (OSError(errno.ENETUNREACH, "private-secret"), "unreachable", "VPN"),
        (ssl.SSLCertVerificationError(1, "private-secret"), "certificate", "certificate chain"),
    ],
)
async def test_connection_diagnostics_explain_safe_cause_and_action(cause, expected, hint):
    def handler(request: httpx.Request) -> httpx.Response:
        """Retain the native exception chain without exposing its arbitrary text."""
        raise httpx.ConnectError("private-secret") from cause

    task = Task(
        id="test",
        input={"turns": [{"prompt": "private-prompt"}]},
        graders=[{"id": "quality", "type": "llm", "evaluator": "GoalAccuracy"}],
    )
    settings = EvaluationModelConfig(
        base_url="https://model.test/v1",
        model="test",
        timeout=12,
        api_key=SecretStr("private-key"),
        headers={"x-token": "private-header"},
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False) as client:
        model = ChatCompletionsEvaluator(settings, client)
        audit = []
        grades, _ = await grade_task(
            task,
            [],
            [Event(kind="message", evidence_id="m", output="private-output")],
            True,
            {},
            model,
            audit.append,
        )
    message = grades[0].error
    assert grades[0].status == "indeterminate"
    assert expected in message and hint in message
    assert "POST https://model.test/v1/chat/completions" in message
    assert "12" in message and "environment proxy variables ignored" in message
    assert "evaluation_model.verify_tls=true" in message
    assert audit[-1]["grade"]["error"] == message
    for secret in [
        "private-secret",
        "private-key",
        "private-header",
        "private-prompt",
        "private-output",
    ]:
        assert secret not in message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure,expected,hint",
    [
        (httpx.ConnectTimeout("private-secret"), "establishment", "evaluation_model.base_url"),
        (httpx.ReadTimeout("private-secret"), "response", "evaluation_model.timeout"),
        (httpx.WriteTimeout("private-secret"), "Sending", "template inputs"),
        (httpx.PoolTimeout("private-secret"), "connection slot", "evaluation_model.concurrency"),
        (TimeoutError("private-secret"), "deadline", "evaluation_model.timeout"),
        (httpx.ProxyError("private-secret"), "Proxy connection", "proxy"),
        (httpx.RemoteProtocolError("private-secret"), "protocol", "HTTP Chat Completions"),
        (httpx.ConnectError("private-secret"), "no classified native cause", "DNS"),
    ],
)
async def test_transport_and_timeout_phases_offer_supported_actions(failure, expected, hint):
    def handler(request: httpx.Request) -> httpx.Response:
        """Raise a phase-specific failure without letting its text reach the user."""
        raise failure

    task = Task(
        id="test",
        input={"turns": [{"prompt": "Question"}]},
        graders=[{"id": "quality", "type": "llm", "evaluator": "GoalAccuracy"}],
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=True) as client:
        model = ChatCompletionsEvaluator(
            EvaluationModelConfig(base_url="http://model.test", model="test"), client
        )
        grades, _ = await grade_task(
            task,
            [],
            [Event(kind="message", evidence_id="m", output="Answer")],
            True,
            {},
            model,
            lambda _: None,
        )
    assert expected in grades[0].error and hint in grades[0].error
    assert "environment proxy variables allowed" in grades[0].error
    assert "private-secret" not in grades[0].error


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,hint",
    [
        (400, "token_limit_parameter"),
        (401, "evaluation_model.auth.api_key"),
        (403, "evaluation_model.headers"),
        (404, "appends /chat/completions"),
        (407, "proxy authentication"),
        (408, "evaluation_model.timeout"),
        (413, "template inputs"),
        (422, "send_temperature"),
        (426, "HTTP API"),
        (429, "evaluation_model.concurrency"),
        (502, "service/gateway health"),
        (504, "evaluation_model.timeout"),
        (418, "access policy"),
    ],
)
async def test_http_statuses_identify_configuration_or_service_remedies(status, hint):
    def handler(request: httpx.Request) -> httpx.Response:
        """Keep provider response bodies untrusted, even on HTTP errors."""
        return httpx.Response(status, text="private-provider-response")

    task = Task(
        id="test",
        input={"turns": [{"prompt": "Question"}]},
        graders=[{"id": "quality", "type": "llm", "evaluator": "GoalAccuracy"}],
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False) as client:
        model = ChatCompletionsEvaluator(
            EvaluationModelConfig(base_url="http://model.test/v1", model="test"), client
        )
        grades, _ = await grade_task(
            task,
            [],
            [Event(kind="message", evidence_id="m", output="Answer")],
            True,
            {},
            model,
            lambda _: None,
        )
    message = grades[0].error
    assert grades[0].status == "indeterminate"
    assert f"HTTP {status}" in message and hint in message
    assert "private-provider-response" not in message


def test_diagnostics_redact_known_secrets_and_bound_cyclic_causes():
    from xeval.evaluation.diagnostics import format_model_request_error

    cause = ConnectionRefusedError(errno.ECONNREFUSED, "private-native-message")
    cause.__cause__ = cause
    error = httpx.ConnectError("private-transport-message")
    error.__cause__ = cause
    settings = EvaluationModelConfig(
        base_url="http://model.test/private-key/private-header",
        model="test",
        api_key=SecretStr("private-key"),
        headers={"x-secret": "private-header"},
        verify_tls=False,
    )
    message = format_model_request_error(error, settings, use_environment_proxy=False)
    assert "<REDACTED>" in message and "refused" in message
    assert "evaluation_model.verify_tls=false" in message
    assert message.count("ConnectionRefusedError") == 1
    for secret in [
        "private-key",
        "private-header",
        "private-native-message",
        "private-transport-message",
    ]:
        assert secret not in message
