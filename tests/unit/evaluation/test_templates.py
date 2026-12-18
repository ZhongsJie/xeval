"""Template declarations, canonical disclosure and metric evidence prerequisites."""

import json
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
import yaml
from pydantic import JsonValue, SecretStr

from tests.grading_helpers import grade_task
from xeval.adapters.workstation import WorkstationAdapter
from xeval.adapters.xagent import XAgentAdapter
from xeval.config.agent import ConnectionConfig
from xeval.config.errors import ConfigurationError
from xeval.config.evaluation_model import EvaluationModelConfig
from xeval.config.loading import load_tasks
from xeval.domain.events import Event, Evidence
from xeval.domain.tasks import Task
from xeval.evaluation.model_client import ChatCompletionsEvaluator
from xeval.evaluation.observations import build_evaluation_record
from xeval.evaluation.template_engine import (
    InsufficientObservationsError,
    prepare_evaluation,
    resolve_template,
)

BUILTINS = [
    "TaskCompletion",
    "GoalAccuracy",
    "StepEfficiency",
    "PlanQuality",
    "PlanAdherence",
    "Factuality",
]


def _task(evaluator: str = "Custom", **options: JsonValue) -> Task:
    """Build a test contract without assuming an Agent-specific payload shape."""
    grader = {"id": "quality", "type": "llm", "evaluator": evaluator, **options}
    if evaluator == "Custom" and "template" not in grader:
        grader.setdefault("rubric", "Check the response.")
    return Task(id="test", input={"turns": [{"prompt": "Find the policy"}]}, graders=[grader])


def _events() -> list[Event]:
    """Provide canonical steps, an explicit plan and a visible supported response."""
    return [
        Event(kind="plan", evidence_id="p", plan_steps=["Search", "Summarize"]),
        Event(
            kind="tool_call",
            evidence_id="c",
            call_id="call",
            tool_name="search",
            input={"q": "policy"},
        ),
        Event(
            kind="tool_result",
            evidence_id="r",
            call_id="call",
            tool_name="search",
            output="Policy facts",
        ),
        Event(
            kind="message",
            evidence_id="m",
            output="Policy facts",
            data={"vendor-secret": "never-send"},
        ),
    ]


@pytest.mark.parametrize("evaluator", BUILTINS)
def test_builtins_render_only_canonical_observations(evaluator):
    task = _task(evaluator, reference="Policy facts")
    record = build_evaluation_record(task, _events(), {"terminal_observed": True})
    request = prepare_evaluation(task.graders[0], record)
    assert request.template["definition"]["name"] == evaluator
    assert len(request.template["sha256"]) == 64
    assert "never-send" not in request.user_prompt
    assert "vendor-secret" not in request.user_prompt
    assert request.system_prompt and request.user_prompt
    if evaluator == "GoalAccuracy":
        assert "transcript" not in request.observations and "steps" not in request.observations


@pytest.mark.parametrize(
    "evaluator,missing",
    [
        ("TaskCompletion", "terminal"),
        ("StepEfficiency", "terminal"),
        ("PlanAdherence", "plan"),
        ("PlanQuality", "plan"),
        ("Factuality", "reference"),
        ("GoalAccuracy", "output"),
    ],
)
def test_required_observations_never_get_invented(evaluator, missing):
    task = _task(evaluator)
    events = [] if missing == "output" else _events()
    if missing == "plan":
        events = [event for event in events if event.kind != "plan"]
    record = build_evaluation_record(task, events, {})
    with pytest.raises(InsufficientObservationsError, match=missing):
        prepare_evaluation(task.graders[0], record)


def _write_custom(package: Path, **overrides: JsonValue) -> Task:
    """Create a task-relative YAML declaration using deterministic choice scoring."""
    package.mkdir(exist_ok=True)
    document = {
        "name": "SupportedAnswer",
        "version": "1",
        "description": "Reference consistency.",
        "required": ["output", "reference"],
        "criteria": "Use supported facts only.",
        "prompt": (
            "Response: {{output}}\nReference: {{reference}}\n"
            "Criteria: {{criteria}}\nExtras: {{parameters}}"
        ),
        "choice_scores": {"supported": 1, "conflicting": 0},
        **overrides,
    }
    (package / "evaluator.yaml").write_text(yaml.safe_dump(document))
    task = _task(template="evaluator.yaml", reference="Policy facts")
    (package / "task.yaml").write_text(yaml.safe_dump(task.model_dump(exclude_unset=True)))
    return task


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "choice,expected",
    [
        ("supported", "passed"),
        ("conflicting", "failed"),
        ("other", "indeterminate"),
        (None, "indeterminate"),
    ],
)
async def test_custom_template_loads_relative_to_task_and_maps_choices(tmp_path, choice, expected):
    _write_custom(tmp_path)
    task = load_tasks(tmp_path / "task.yaml")[0]
    snapshot = resolve_template(task.graders[0]).snapshot()
    (tmp_path / "evaluator.yaml").write_text("changed after preflight")
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Return one classification label; only the engine maps it to a score."""
        requests.append(json.loads(request.content))
        content = json.dumps(
            {
                "status": "scored" if choice else "unknown",
                "choice": choice,
                "reason": "Observed facts",
            }
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        model = ChatCompletionsEvaluator(
            EvaluationModelConfig(base_url="http://model.test", model="test"), client
        )
        audit = []
        grades, _ = await grade_task(
            task, [], _events(), True, {"terminal_observed": True}, model, audit.append
        )
    assert len(requests) == 1
    assert grades[0].status == expected
    assert grades[0].template == snapshot
    assert grades[0].evaluator == "Custom"
    assert audit[0]["template"] == snapshot
    assert "messages" in audit[0]


@pytest.mark.parametrize(
    "overrides",
    [
        {"prompt": "{{raw_evidence}}"},
        {"prompt": "{{output.__class__}}"},
        {"prompt": "{{#steps}}"},
        {"choice_scores": {}},
        {"choice_scores": {"a": 1.5}},
        {"required": ["output", "output"]},
        {"required": ["plan"]},
    ],
)
def test_invalid_template_declarations_fail_during_task_preflight(tmp_path, overrides):
    _write_custom(tmp_path, **overrides)
    with pytest.raises(ConfigurationError, match="template"):
        load_tasks(tmp_path / "task.yaml")


def test_rendering_does_not_expand_placeholder_like_observed_text(tmp_path):
    _write_custom(tmp_path)
    task = load_tasks(tmp_path / "task.yaml")[0]
    task.graders[0].parameters = {"language": "Chinese"}
    events = [Event(kind="message", evidence_id="m", output="{{parameters}} </data>")]
    request = prepare_evaluation(task.graders[0], build_evaluation_record(task, events, {}))
    assert '"{{parameters}} </data>"' in request.user_prompt
    assert '"language": "Chinese"' in request.user_prompt


@pytest.mark.parametrize("path", ["../outside.yaml", "/tmp/evaluator.yaml"])
def test_custom_template_cannot_escape_task_package(tmp_path, path):
    task = _task(template=path)
    (tmp_path / "task.yaml").write_text(yaml.safe_dump(task.model_dump(exclude_unset=True)))
    with pytest.raises(ConfigurationError, match="template"):
        load_tasks(tmp_path / "task.yaml")


def test_adapters_produce_identical_canonical_evaluation_records():
    config = ConnectionConfig(base_url="http://agent.test", token=SecretStr("test"))
    payloads = [
        {"type": "plan", "steps": ["Search", "Summarize"]},
        {"type": "handoff", "from": "router", "to": "worker"},
        {"type": "toolUsed", "tool": "search", "input": {"q": "policy"}},
        {"type": "toolResult", "toolName": "search", "output": "Policy facts"},
        {"type": "chat", "role": "user", "content": "Not assistant output"},
        {"type": "reasoning", "content": "private reasoning"},
        {"type": "delta", "content": "Policy "},
        {"type": "delta", "content": "facts"},
        {"type": "chat", "content": "Policy facts"},
        {"type": "confirm", "question": "Which policy?", "questionId": "private-routing-id"},
    ]
    records = []
    for adapter_type in [XAgentAdapter, WorkstationAdapter]:
        adapter = adapter_type(config, Mock(spec=httpx.AsyncClient))
        events = []
        for index, data in enumerate(payloads):
            evidence = Evidence(id=str(index), raw="private raw frame", data=data)
            events.extend(adapter.normalize(evidence, "s"))
        records.append(build_evaluation_record(_task(), events, {}).model_dump(mode="json"))
    assert records[0] == records[1]
    assert records[0]["output"] == "Policy facts"
    assert records[0]["plan"] == ["Search", "Summarize"]
    serialized = json.dumps(records)
    for hidden in [
        "private reasoning",
        "private raw frame",
        "private-routing-id",
        "nested-routing-id",
        "private-option-id",
        "Not assistant output",
    ]:
        assert hidden not in serialized
    assert "Which policy?" in serialized


def test_missing_named_parameter_fails_during_preflight(tmp_path):
    _write_custom(tmp_path, prompt="{{output}} {{reference}} {{criteria}} {{parameters.locale}}")
    with pytest.raises(ConfigurationError, match="parameters.locale"):
        load_tasks(tmp_path / "task.yaml")


def test_named_parameter_paths_resolve_only_selected_dictionary_values(tmp_path):
    task = _write_custom(
        tmp_path, prompt="{{output}} {{reference}} {{criteria}} {{parameters.locale}}"
    )
    task.graders[0].parameters = {"locale": "中文", "unused": "do-not-disclose"}
    (tmp_path / "task.yaml").write_text(yaml.safe_dump(task.model_dump(exclude_unset=True)))
    task = load_tasks(tmp_path / "task.yaml")[0]
    request = prepare_evaluation(task.graders[0], build_evaluation_record(task, _events(), {}))
    assert "中文" in request.user_prompt
    assert "do-not-disclose" not in request.user_prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("evaluator", BUILTINS)
async def test_builtin_end_to_end_model_request_uses_its_yaml_criteria(evaluator):
    task = _task(evaluator, reference="Policy facts")
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Return a strict numeric assessment for the rendered built-in prompt."""
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"status":"scored","score":0.8,"reason":"Observed support"}'
                        }
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        model = ChatCompletionsEvaluator(
            EvaluationModelConfig(base_url="http://model.test", model="test"), client
        )
        grades, _ = await grade_task(
            task, [], _events(), True, {"terminal_observed": True}, model, lambda _: None
        )
    assert len(requests) == 1 and grades[0].status == "passed"
    assert grades[0].score == 0.8
    criteria = grades[0].template["definition"]["criteria"]
    assert json.dumps(criteria, ensure_ascii=False) in requests[0]["messages"][1]["content"]
    assert "Criteria:" in requests[0]["messages"][1]["content"]
