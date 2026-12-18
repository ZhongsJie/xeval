"""Validate model contracts, input disclosure and bounded HTTP grading."""

import asyncio
import json
from typing import Any, NoReturn

import httpx
import pytest
from pydantic import JsonValue, SecretStr, ValidationError

from tests.grading_helpers import grade_task
from xeval.config.evaluation_model import EvaluationModelConfig
from xeval.domain.events import Event
from xeval.domain.observations import EvaluationRecord
from xeval.domain.tasks import Task
from xeval.evaluation.model_client import (
    ChatCompletionsEvaluator,
    ModelEvaluationError,
    ModelEvaluationVerdict,
)
from xeval.evaluation.template_engine import prepare_evaluation


def _task(**options: JsonValue) -> Task:
    """Build an opt-in model grading task without calling remote services."""
    return Task(
        id="quality",
        input={"turns": [{"prompt": "Original input"}]},
        graders=[
            {"id": "quality", "type": "llm", "rubric": "Assess relevance to input.", **options}
        ],
    )


def _events() -> list[Event]:
    """Provide user-visible output plus a tool record that requires explicit opt-in."""
    return [
        Event(kind="tool_result", evidence_id="tool", output="private tool content"),
        Event(kind="message", evidence_id="answer", output="Final answer", data={"type": "chat"}),
    ]


def _response(content: str, **extra: Any) -> dict[str, Any]:
    """Build a model response envelope with reported token counts."""
    return {
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
        **extra,
    }


@pytest.mark.parametrize(
    "options",
    [
        {"threshold": -0.1},
        {"threshold": 1.1},
        {"threshold": float("nan")},
        {"rubric": " "},
        {"include": []},
        {"include": ["output", "output"]},
        {"include": ["raw_evidence"]},
        {"assertions": []},
    ],
)
def test_invalid_llm_grader_settings_fail_locally(options):
    with pytest.raises(ValidationError):
        _task(**options)


@pytest.mark.parametrize(
    "value",
    [
        {"status": "scored", "score": None, "reason": "unknown"},
        {"status": "unknown", "score": 1, "reason": "unknown"},
        {"status": "scored", "score": True, "reason": "yes"},
        {"status": "scored", "score": "0.9", "reason": "yes"},
        {"status": "scored", "score": 2, "reason": "yes"},
        {"status": "scored", "score": 1, "reason": "", "extra": "no"},
    ],
)
def test_verdict_rejects_inconsistent_or_coerced_scores(value):
    with pytest.raises(ValidationError):
        ModelEvaluationVerdict.model_validate_json(json.dumps(value))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "score,expected",
    [(0, "failed"), (0.69, "failed"), (0.7, "passed"), (1, "passed"), (None, "indeterminate")],
)
async def test_threshold_unknown_and_default_disclosure(score, expected):
    requests, audit = [], []
    content = json.dumps(
        {
            "status": "unknown" if score is None else "scored",
            "score": score,
            "reason": "Assessment grounded in supplied observations",
        }
    )

    def handler(request: httpx.Request) -> httpx.Response:
        """Check independent auth and return one structured verdict without network."""
        assert request.headers["Authorization"] == "Bearer evaluation_model-secret"
        assert "id-token" not in request.headers
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=_response(content))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        evaluation_model = ChatCompletionsEvaluator(
            EvaluationModelConfig(
                base_url="http://evaluation_model.test/v1",
                model="test-model",
                api_key=SecretStr("evaluation_model-secret"),
            ),
            client,
        )
        task = _task(reference="A known reference")
        grades, cancelled = await grade_task(
            task, [], _events(), True, {"status": "completed"}, evaluation_model, audit.append
        )
        await evaluation_model.aclose()
        assert not client.is_closed
    assert not cancelled
    grade = grades[0]
    assert grade.status == expected and grade.score == score
    assert grade.evaluation_model_usage.total_tokens == 15
    payload = json.loads(requests[0]["messages"][1]["content"])
    assert payload["reference"] == "A known reference"
    assert payload["observations"]["output"] == "Final answer"
    assert "transcript" not in payload["observations"]
    assert "private tool content" not in json.dumps(payload)
    assert "evaluation_model-secret" not in json.dumps(audit)
    assert audit[-1]["raw_output"] == content


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        _response("not JSON"),
        _response('{"status":"scored","score":99,"reason":"bad"}'),
        {"choices": []},
        {"choices": [None]},
        {"choices": [{"message": []}]},
        {"choices": [{"message": {"content": "{}"}, "finish_reason": "length"}]},
    ],
)
async def test_invalid_model_responses_remain_indeterminate(response):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=response))
    ) as client:
        evaluation_model = ChatCompletionsEvaluator(
            EvaluationModelConfig(base_url="http://evaluation_model.test", model="test"), client
        )
        records = []
        grades, _ = await grade_task(
            _task(), [], _events(), True, {}, evaluation_model, records.append
        )
    assert grades[0].status == "indeterminate" and grades[0].error
    if response.get("choices") and isinstance(response["choices"][0], dict):
        message = response["choices"][0].get("message")
        if isinstance(message, dict) and message.get("content") == "not JSON":
            assert records[-1]["raw_output"] == "not JSON"


@pytest.mark.asyncio
async def test_missing_output_and_input_limits_skip_network():
    def handler(request: httpx.Request) -> httpx.Response:
        """Reject network use when a local evidence/resource check must fail."""
        raise AssertionError("must not call evaluation_model")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        evaluation_model = ChatCompletionsEvaluator(
            EvaluationModelConfig(
                base_url="http://evaluation_model.test", model="test", max_input_chars=1
            ),
            client,
        )
        for events in ([], _events()):
            grades, _ = await grade_task(
                _task(), [], events, False, {}, evaluation_model, lambda _: None
            )
            assert grades[0].status == "indeterminate" and grades[0].error


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["http", "timeout", "transport"])
async def test_errors_are_sanitized(kind):
    def handler(request: httpx.Request) -> httpx.Response:
        """Simulate untrusted provider errors while keeping keys out of messages."""
        if kind == "http":
            return httpx.Response(401, text="sensitive-provider-body")
        if kind == "timeout":
            raise httpx.ReadTimeout("sensitive-provider-body")
        raise httpx.ConnectError("sensitive-provider-body")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        evaluation_model = ChatCompletionsEvaluator(
            EvaluationModelConfig(base_url="http://evaluation_model.test", model="test"), client
        )
        with pytest.raises(ModelEvaluationError) as error:
            await evaluation_model.assess(
                prepare_evaluation(
                    _task().graders[0], EvaluationRecord(input="Test", output="test")
                )
            )
    assert "sensitive-provider-body" not in str(error.value)


@pytest.mark.asyncio
async def test_evaluation_model_concurrency_limit_is_independent():
    active = peak = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        """Hold a grading slot briefly to expose overlap across model calls."""
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return httpx.Response(200, json=_response('{"status":"scored","score":1,"reason":"ok"}'))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        evaluation_model = ChatCompletionsEvaluator(
            EvaluationModelConfig(
                base_url="http://evaluation_model.test", model="test", concurrency=1
            ),
            client,
        )
        await asyncio.gather(
            *(
                evaluation_model.assess(
                    prepare_evaluation(
                        _task().graders[0], EvaluationRecord(input="Test", output="test")
                    )
                )
                for _ in range(3)
            )
        )
    assert peak == 1


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "http://user:secret@host",
        "http://host?q=secret",
        "http://host#fragment",
    ],
)
def test_evaluation_model_profile_rejects_unsafe_endpoint_shapes(url):
    with pytest.raises(ValidationError):
        EvaluationModelConfig(base_url=url, model="test")


@pytest.mark.asyncio
async def test_cancellation_before_grading_prevents_any_model_request():
    def handler(request: httpx.Request) -> httpx.Response:
        """Reject grading requests after the trial was externally cancelled."""
        raise AssertionError("must not call evaluation_model")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        evaluation_model = ChatCompletionsEvaluator(
            EvaluationModelConfig(base_url="http://evaluation_model.test", model="test"), client
        )
        audit = []
        grades, cancelled = await grade_task(
            _task(), [], _events(), False, {"status": "cancelled"}, evaluation_model, audit.append
        )
    assert cancelled and grades[0].status == "indeterminate"
    assert not any(record["status"] == "requested" for record in audit)


@pytest.mark.asyncio
async def test_provider_can_choose_completion_limit_and_omit_temperature():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Record compatible payload settings without imposing unsupported options."""
        seen.append(json.loads(request.content))
        return httpx.Response(
            200, json=_response('{"status":"unknown","score":null,"reason":"No reference"}')
        )

    config = EvaluationModelConfig(
        base_url="http://evaluation_model.test/v1",
        model="test",
        send_temperature=False,
        token_limit_parameter="max_completion_tokens",
        max_tokens=200,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await ChatCompletionsEvaluator(config, client).assess(
            prepare_evaluation(_task().graders[0], EvaluationRecord(input="Test", output="test"))
        )
    assert seen[0]["max_completion_tokens"] == 200
    assert "max_tokens" not in seen[0] and "temperature" not in seen[0]


@pytest.mark.asyncio
async def test_evaluation_model_deadline_and_response_limit_produce_unknown_grades():
    async def slow(request: httpx.Request) -> httpx.Response:
        """Wait beyond the configured deadline to exercise real timeout handling."""
        await asyncio.sleep(1)
        return httpx.Response(200, json=_response("{}"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
        evaluation_model = ChatCompletionsEvaluator(
            EvaluationModelConfig(
                base_url="http://evaluation_model.test", model="test", timeout=0.01
            ),
            client,
        )
        grades, _ = await grade_task(
            _task(), [], _events(), True, {}, evaluation_model, lambda _: None
        )
        assert grades[0].status == "indeterminate" and "timed out" in grades[0].error
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text="too long"))
    ) as client:
        evaluation_model = ChatCompletionsEvaluator(
            EvaluationModelConfig(
                base_url="http://evaluation_model.test", model="test", max_response_chars=1
            ),
            client,
        )
        with pytest.raises(ModelEvaluationError, match="max_response_chars"):
            await evaluation_model.assess(
                prepare_evaluation(
                    _task().graders[0], EvaluationRecord(input="Test", output="test")
                )
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("api_key", [None, "model-secret"])
async def test_custom_headers_are_sent_with_explicit_auth_precedence(api_key):
    def handler(request: httpx.Request) -> httpx.Response:
        """Inspect only the model request and return a structured assessment."""
        assert request.headers["x-workspace-id"] == "workspace-secret"
        assert request.headers["authorization"] == (
            "Bearer model-secret" if api_key else "Custom gateway-secret"
        )
        assert len(request.headers.get_list("authorization")) == 1
        return httpx.Response(
            200, json=_response('{"status":"scored","score":1,"reason":"Supported"}')
        )

    settings = EvaluationModelConfig(
        base_url="http://model.test/v1",
        model="test",
        api_key=SecretStr(api_key) if api_key else None,
        headers={"X-Workspace-ID": "workspace-secret", "Authorization": "Custom gateway-secret"},
    )
    assert "workspace-secret" not in repr(settings) + str(settings.snapshot())
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await ChatCompletionsEvaluator(settings, client).assess(
            prepare_evaluation(_task().graders[0], EvaluationRecord(input="Test", output="test"))
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("verify_tls", [None, True, False])
async def test_owned_model_client_applies_configured_tls_verification(monkeypatch, verify_tls):
    """Capture real client construction without opening a network connection."""
    constructor = httpx.AsyncClient
    options = []

    def capture(**kwargs: Any) -> httpx.AsyncClient:
        """Preserve the real HTTP client while recording its TLS configuration."""
        options.append(kwargs)
        return constructor(**kwargs)

    monkeypatch.setattr("xeval.evaluation.model_client.httpx.AsyncClient", capture)
    configuration = {"base_url": "https://model.test/v1", "model": "test"}
    if verify_tls is not None:
        configuration["verify_tls"] = verify_tls
    settings = EvaluationModelConfig(**configuration)
    model = ChatCompletionsEvaluator(settings)
    try:
        expected = True if verify_tls is None else verify_tls
        assert options[0]["verify"] is expected
        assert options[0]["trust_env"] is False
        assert model.snapshot()["verify_tls"] is expected
        assert not model._client.is_closed
    finally:
        await model.aclose()
    assert model._client.is_closed


@pytest.mark.asyncio
async def test_injected_model_client_retains_tls_policy_and_ownership(monkeypatch):
    client = httpx.AsyncClient(verify=True, trust_env=False)

    def forbidden(**kwargs: Any) -> NoReturn:
        """Reject attempts to replace or reconfigure the caller-owned client."""
        raise AssertionError("must retain the injected HTTP client")

    monkeypatch.setattr("xeval.evaluation.model_client.httpx.AsyncClient", forbidden)
    try:
        model = ChatCompletionsEvaluator(
            EvaluationModelConfig(base_url="https://model.test", model="test", verify_tls=False),
            client,
        )
        assert model._client is client
        await model.aclose()
        assert not client.is_closed
    finally:
        await client.aclose()
