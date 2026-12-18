"""Exercise mixed grading through the real adapter, scheduler and persistence."""

import asyncio
import json
import socket
from pathlib import Path
from typing import NoReturn

import httpx
import pytest
from pydantic import SecretStr
from typer.testing import CliRunner

from tests.config_helpers import toml_text
from xeval.adapters.xagent import XAgentAdapter
from xeval.application.service import run_evaluation
from xeval.cli import app
from xeval.config.agent import ConnectionConfig
from xeval.config.errors import ConfigurationError
from xeval.config.evaluation_model import EvaluationModelConfig
from xeval.domain.tasks import BatchOptions, Task
from xeval.evaluation.model_client import ChatCompletionsEvaluator


def _task() -> Task:
    """Build an opt-in model grading task without calling remote services."""
    return Task(
        id="mixed",
        input={"turns": [{"prompt": "Answer the question"}]},
        graders=[
            {
                "type": "code",
                "id": "routing",
                "assertions": [{"kind": "tool_called", "config": {"tool": "search"}}],
            },
            {
                "id": "quality",
                "type": "llm",
                "rubric": "The answer should address the input.",
                "threshold": 0.8,
                "include": ["input", "output", "transcript"],
            },
        ],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "evaluation_model_behavior", ["pass", "fail", "invalid", "cancel", "transport"]
)
async def test_mixed_grading_preserves_agent_evidence_and_separate_usage(
    tmp_path, evaluation_model_behavior
):
    requests = []
    sessions = 0

    def agent_handler(request: httpx.Request) -> httpx.Response:
        """Run a completed Agent session without giving it evaluation_model credentials."""
        nonlocal sessions
        assert request.headers["id-token"] == "agent-key"
        assert "authorization" not in request.headers
        if request.url.path.endswith("sessionId"):
            sessions += 1
            return httpx.Response(200, json={"success": True, "data": {"sessionId": str(sessions)}})
        if request.method == "POST":
            return httpx.Response(200, json={"success": True})
        events = [
            {"type": "toolUsed", "tool": "search", "eventId": "1"},
            {"type": "chat", "content": "An observed answer", "eventId": "2"},
            {"type": "end", "eventId": "3", "usage": {"total_tokens": 5}},
        ]
        return httpx.Response(200, text="".join("data: " + json.dumps(e) + "\n\n" for e in events))

    async def evaluation_model_handler(request: httpx.Request) -> httpx.Response:
        """Return a quality grade or cancellation independently of target execution."""
        assert request.headers["authorization"] == "Bearer evaluation_model-key"
        assert "id-token" not in request.headers
        body = json.loads(request.content)
        requests.append(body)
        if evaluation_model_behavior == "cancel":
            raise asyncio.CancelledError()
        if evaluation_model_behavior == "transport":
            raise httpx.ConnectError("private-transport-details") from socket.gaierror(
                socket.EAI_NONAME, "private-native-details"
            )
        content = json.dumps(
            {
                "status": "scored",
                "score": 0.9 if evaluation_model_behavior == "pass" else 0.5,
                "reason": "Assessment of the observed answer",
            }
        )
        if evaluation_model_behavior == "invalid":
            content = "malformed-model-answer"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
            },
        )

    config = ConnectionConfig(base_url="http://agent.test", token=SecretStr("agent-key"))
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(agent_handler)) as agent_http,
        httpx.AsyncClient(
            transport=httpx.MockTransport(evaluation_model_handler)
        ) as evaluation_model_http,
    ):
        evaluation_model = ChatCompletionsEvaluator(
            EvaluationModelConfig(
                base_url="http://evaluation_model.test/v1",
                model="mock-evaluation_model",
                api_key=SecretStr("evaluation_model-key"),
            ),
            evaluation_model_http,
        )
        summary = await run_evaluation(
            [_task()],
            BatchOptions(repeat=2),
            config,
            tmp_path,
            lambda _: XAgentAdapter(config, agent_http),
            evaluation_model=evaluation_model,
        )
    assert sessions == (1 if evaluation_model_behavior == "cancel" else 2)
    for trial in summary["trials"]:
        assert trial["grades"][0]["status"] == "passed"
        expected = {
            "pass": "passed",
            "fail": "failed",
            "invalid": "indeterminate",
            "cancel": "indeterminate",
            "transport": "indeterminate",
        }[evaluation_model_behavior]
        assert trial["evaluation_status"] == expected
        assert trial["token_usage"]["total_tokens"] == 5
        assert trial["execution_status"] == "completed"
        assert trial["assessment_status"] == (
            "cancelled" if evaluation_model_behavior == "cancel" else "completed"
        )
        directory = Path(summary["directory"]) / trial["trial_id"]
        public_record = json.loads(
            (
                directory / "assessments" / trial["assessment_id"] / "evaluation_record.json"
            ).read_text()
        )
        assert public_record["output"] == "An observed answer"
        assert all("data" not in step for step in public_record["transcript"])
        assert len(trial["grades"][1]["template"]["sha256"]) == 64
        assert trial["grades"][1]["evaluator"] == "Custom"
        audit = (
            directory / "assessments" / trial["assessment_id"] / "model_evaluations.jsonl"
        ).read_text()
        assert "evaluation_model-key" not in audit + (directory / "config.json").read_text()
        assert "agent-key" not in audit
        assert '"status": "requested"' in audit
        assert (directory / "evidence.jsonl").read_text().count('"id":') == 3
        assert json.loads((directory / "transcript.json").read_text())["terminal_observed"] is True
    assert summary["token_usage"]["total_tokens"] == sessions * 5
    assert summary["evaluation_model_token_usage"]["total_tokens"] == (
        28 if evaluation_model_behavior in {"pass", "fail", "invalid"} else None
    )
    selected = json.loads(requests[0]["messages"][1]["content"])["observations"]
    assert selected["transcript"][0]["kind"] == "tool_call"
    assert all("data" not in record for record in selected["transcript"])
    serialized = json.dumps(summary)
    if evaluation_model_behavior == "transport":
        assert "DNS lookup failed" in serialized
        assert "private-transport-details" not in serialized
        assert "private-native-details" not in serialized
    if evaluation_model_behavior == "pass":
        assert summary["passed"] == 2
        assert all(trial["grades"][1]["score"] == 0.9 for trial in summary["trials"])


@pytest.mark.asyncio
async def test_missing_evaluation_model_fails_before_agent_or_artifact_creation(tmp_path):
    def forbidden(config: ConnectionConfig) -> NoReturn:
        """Reject target-client construction after failed preflight."""
        raise AssertionError("must not construct adapter")

    config = ConnectionConfig(base_url="http://agent.test", token=SecretStr("agent-key"))
    with pytest.raises(ConfigurationError, match="evaluation_model"):
        await run_evaluation([_task()], BatchOptions(), config, tmp_path / "output", forbidden)
    assert not (tmp_path / "output").exists()


def test_cli_requires_evaluation_model_for_llm_task_before_http(tmp_path):
    import yaml

    task = tmp_path / "task.yaml"
    task.write_text(yaml.safe_dump(_task().model_dump(mode="json", exclude_unset=True)))
    config = tmp_path / "xeval.toml"
    config.write_text(
        toml_text(
            {
                "agent": {
                    "adapter": "xagent",
                    "base_url": "http://agent.test",
                    "auth": {"id_token": "target-secret"},
                }
            }
        )
    )
    result = CliRunner().invoke(app, ["run", "--task", str(task), "--config", str(config)])
    assert result.exit_code == 2 and "[evaluation_model]" in result.output
    assert "target-secret" not in result.output
    validation = CliRunner().invoke(app, ["validate", str(task)])
    assert validation.exit_code == 0


@pytest.mark.parametrize("json_output", [False, True])
@pytest.mark.parametrize("model_failure", [False, True])
def test_cli_loads_unified_configuration_and_serializes_scores(
    tmp_path, monkeypatch, model_failure, json_output
):
    import yaml

    constructor = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve both protocols while checking that their credentials stay separate."""
        if request.url.host == "evaluation_model.test":
            assert request.headers["authorization"] == "Bearer evaluation_model-only-secret"
            assert "id-token" not in request.headers
            if model_failure:
                raise httpx.ConnectError("private-provider-details") from socket.gaierror(
                    socket.EAI_NONAME, "private-native-details"
                )
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "status": "scored",
                                        "score": 0.9,
                                        "reason": "Relevant to input",
                                    }
                                )
                            },
                            "finish_reason": "stop",
                        }
                    ]
                },
            )
        assert request.headers["id-token"] == "target-only-secret"
        assert "authorization" not in request.headers
        if request.url.path.endswith("sessionId"):
            return httpx.Response(200, json={"success": True, "data": {"sessionId": "s"}})
        if request.method == "POST":
            return httpx.Response(200, json={"success": True})
        events = [
            {"type": "toolUsed", "tool": "search", "eventId": "1"},
            {"type": "chat", "content": "Answer", "eventId": "2"},
            {"type": "end", "eventId": "3"},
        ]
        return httpx.Response(200, text="".join("data: " + json.dumps(e) + "\n\n" for e in events))

    monkeypatch.setattr(
        "httpx.AsyncClient",
        lambda **kwargs: constructor(transport=httpx.MockTransport(handler), **kwargs),
    )
    task = tmp_path / "task.yaml"
    task.write_text(yaml.safe_dump(_task().model_dump(mode="json", exclude_unset=True)))
    config = tmp_path / "xeval.toml"
    config.write_text(
        toml_text(
            {
                "agent": {
                    "adapter": "xagent",
                    "base_url": "http://agent.test",
                    "auth": {"id_token": "target-only-secret"},
                },
                "evaluation_model": {
                    "base_url": "http://evaluation_model.test/v1",
                    "model": "test-evaluation_model",
                    "auth": {"api_key": "evaluation_model-only-secret"},
                },
            }
        )
    )
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--task",
            str(task),
            "--config",
            str(config),
            "--output",
            str(tmp_path / "output"),
            *(["--json"] if json_output else []),
        ],
    )
    assert result.exit_code == (1 if model_failure else 0), result.output
    if json_output:
        summary = json.loads(result.output)
    else:
        assert "Evaluation finished" in result.output
        paths = list((tmp_path / "output").glob("*/summary.json"))
        assert len(paths) == 1
        summary = json.loads(paths[0].read_text())
        if model_failure:
            assert "DNS lookup failed" in result.output
            assert "evaluation_model.base_url" in result.output
    grade = summary["trials"][0]["grades"][1]
    if model_failure:
        assert grade["status"] == "indeterminate"
        assert "DNS lookup failed" in grade["error"]
        assert "evaluation_model.base_url" in grade["error"]
        assert "private-provider-details" not in result.output
        assert "private-native-details" not in result.output
    else:
        assert grade["score"] == 0.9
    assert (
        "evaluation_model-only-secret" not in result.output
        and "target-only-secret" not in result.output
    )


@pytest.mark.parametrize("configured_model", [False, True])
def test_no_grade_mixed_task_needs_no_model_client(tmp_path, monkeypatch, configured_model):
    import yaml

    from tests.integration.test_cli import _sse, _transport

    task = tmp_path / "task.yaml"
    task.write_text(yaml.safe_dump(_task().model_dump(mode="json", exclude_unset=True)))
    settings = {
        "agent": {
            "adapter": "xagent",
            "base_url": "http://agent.test",
            "auth": {"id_token": "target-secret"},
        }
    }
    if configured_model:
        settings["evaluation_model"] = {"base_url": "http://model.test/v1", "model": "unused"}
    config = tmp_path / "xeval.toml"
    config.write_text(toml_text(settings))

    def forbidden(*args, **kwargs):
        """Reject model acquisition even when a model configuration exists."""
        raise AssertionError("must not create scoring client")

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve only the Agent protocol for deferred grading."""
        assert request.url.host == "agent.test"
        if request.url.path.endswith("sessionId"):
            return httpx.Response(200, json={"success": True, "data": {"sessionId": "s"}})
        if request.method == "POST":
            return httpx.Response(200, json={"success": True})
        return httpx.Response(200, text=_sse({"type": "end", "eventId": "1"}))

    _transport(monkeypatch, handler)
    monkeypatch.setattr("xeval.cli.evaluation.ChatCompletionsEvaluator", forbidden)
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--task",
            str(task),
            "--config",
            str(config),
            "--output",
            str(tmp_path / "results"),
            "--no-grade",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)
    assert summary["assessment"] == {"skipped": 1}
    assert summary["evaluation"] == {"not_evaluated": 1}
    assert summary["trials"][0]["grades"] == []
