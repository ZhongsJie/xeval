"""Render and execute independent model API test cases."""

import asyncio
import json
import os
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Literal

import httpx
from pydantic import AwareDatetime, Field, JsonValue, SecretStr, TypeAdapter, field_validator

from xeval.config.evaluation_model import EvaluationModelSettings
from xeval.domain.base import DisplayName, StrictModel
from xeval.domain.templates import TEMPLATE_VARIABLE_PATTERN

ApiType = Literal["responses", "completions", "messages"]
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class ModelEvalInput(StrictModel):
    """Define one case with an optional display label."""

    id: DisplayName
    label: DisplayName | None = None
    variables: dict[str, JsonValue]
    expected_tool: DisplayName


class ModelEvalDataset(StrictModel):
    """Group independent inputs and expectations for a test run."""

    id: DisplayName
    inputs: list[ModelEvalInput] = Field(min_length=1)


class ModelEvalHeaderEnv(StrictModel):
    """Reference a header value in the process environment."""

    env: DisplayName


class ModelEvalRequest(StrictModel):
    """Bind the complete endpoint URL to the JSON body template it accepts."""

    url: str
    body_template: DisplayName
    headers: dict[str, SecretStr | ModelEvalHeaderEnv] = Field(
        default_factory=dict, exclude=True, repr=False
    )

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        """Validate the endpoint while preserving its exact path."""
        EvaluationModelSettings.validate_base_url(value)
        return value

    def resolve_headers(self) -> dict[str, str]:
        """Read header values once and validate them without exposing credentials."""
        values = {}
        for name, source in self.headers.items():
            if isinstance(source, ModelEvalHeaderEnv):
                value = os.environ.get(source.env)
                if not value:
                    raise ValueError(
                        f"Missing model request header environment variable: {source.env}"
                    )
                source = SecretStr(value)
            values[name] = source
        normalized = EvaluationModelSettings.validate_headers(values)
        return {name: secret.get_secret_value() for name, secret in normalized.items()}


class ModelEvalOutput(StrictModel):
    """Select a provider response shape and a check for that output."""

    type: ApiType
    check: Literal["tool_call"]


class ModelEvalTask(StrictModel):
    """Define the request and output contract independently of evaluation inputs."""

    kind: Literal["model-eval"]
    id: DisplayName
    request: ModelEvalRequest
    output: ModelEvalOutput


class ModelEvalTrial(StrictModel):
    """Record the observed output and verdict for one model request."""

    task_id: str | None = None
    duration_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    input_id: str
    input_label: DisplayName | None = None
    input_text: str | None = None
    attempt: int
    status: Literal["passed", "failed", "error"]
    expected_tool: str
    tool_calls: list[str] = Field(default_factory=list)
    output: dict[str, JsonValue] | None = None
    error: str | None = None


class ModelEvalInputRecord(StrictModel):
    """Store dataset variables and one rendered request body per task input."""

    task_id: str
    input_id: str
    input_label: DisplayName | None = None
    expected_tool: str
    variables: dict[str, JsonValue] = Field(default_factory=dict)
    request_body: dict[str, JsonValue] | None = None


class ModelEvalReport(StrictModel):
    """Collect ordered trial results and verdict counts for a model evaluation batch."""

    started_at: AwareDatetime | None = None
    duration_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    task_id: str
    dataset_id: str
    output_type: ApiType | Literal["mixed"]
    check: Literal["tool_call"]
    repeat: int
    concurrency: int
    counts: dict[str, int]
    input_records: list[ModelEvalInputRecord] = Field(default_factory=list)
    trials: list[ModelEvalTrial]


def _load_body_template(task_directory: Path, reference: str) -> dict[str, JsonValue]:
    """Read a JSON object from a template file inside the task package."""
    template = Path(reference)
    directory = task_directory.resolve()
    path = (directory / template).resolve()
    if template.is_absolute() or not path.is_relative_to(directory):
        raise ValueError("Request body template must be a task-relative file")
    try:
        return _JSON_OBJECT.validate_python(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        raise ValueError("Request body template must be a readable JSON object") from None


def _render(value: JsonValue, variables: dict[str, JsonValue]) -> JsonValue:
    """Render values once, preserving JSON types for whole-value placeholders."""

    def resolve(name: str) -> JsonValue:
        """Resolve a dotted name through input mappings."""
        current: JsonValue = variables
        for key in name.split("."):
            if not isinstance(current, dict) or key not in current:
                raise ValueError(f"Missing template variable: {name}")
            current = current[key]
        return current

    def interpolate(name: str) -> str:
        """Convert an input to text when it forms part of a larger string."""
        resolved = resolve(name)
        return resolved if isinstance(resolved, str) else json.dumps(resolved, ensure_ascii=False)

    if isinstance(value, str):
        match = TEMPLATE_VARIABLE_PATTERN.fullmatch(value)
        if match:
            return resolve(match[1])
        if "{{" in TEMPLATE_VARIABLE_PATTERN.sub("", value):
            raise ValueError("Invalid template placeholder")
        return TEMPLATE_VARIABLE_PATTERN.sub(lambda match: interpolate(match[1]), value)
    if isinstance(value, list):
        return [_render(item, variables) for item in value]
    if isinstance(value, dict):
        return {key: _render(item, variables) for key, item in value.items()}
    return value


def _blocks(value: JsonValue) -> list[dict[str, JsonValue]]:
    """Validate a provider array of structured output blocks."""
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError("Invalid model response structure")
    return _JSON_OBJECT_LIST.validate_python(value)


_JSON_OBJECT_LIST = TypeAdapter(list[dict[str, JsonValue]])


def _tool_names(api: ApiType, output: dict[str, JsonValue]) -> list[str]:
    """Read structured function calls across all returned choices or blocks."""
    if api == "completions":
        calls = []
        choices = _blocks(output.get("choices"))
        if not choices:
            raise ValueError("Model response contains no choices")
        for choice in choices:
            message = _JSON_OBJECT.validate_python(choice.get("message"))
            tool_calls = message.get("tool_calls")
            if tool_calls is not None:
                for call in _blocks(tool_calls):
                    if call.get("type") == "function":
                        calls.append(_JSON_OBJECT.validate_python(call.get("function")))
    elif api == "responses":
        calls = [
            item for item in _blocks(output.get("output")) if item.get("type") == "function_call"
        ]
    else:
        calls = [item for item in _blocks(output.get("content")) if item.get("type") == "tool_use"]

    names = []
    for call in calls:
        name = call.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError("Model response contains an unnamed tool call")
        names.append(name)
    return names


def _input_text(
    api: ApiType,
    body: dict[str, JsonValue],
    variables: dict[str, JsonValue] | None = None,
) -> str | None:
    """Return the dataset prompt or, when absent, user-role text without system prompts."""
    if variables is not None:
        prompt = variables.get("prompt")
        if isinstance(prompt, str):
            return prompt
    value = body.get("input" if api == "responses" else "messages")
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, list):
        user_texts = [
            message["content"]
            for message in value
            if isinstance(message, dict)
            and message.get("role") == "user"
            and isinstance(message.get("content"), str)
        ]
        if user_texts:
            return "\n\n".join(user_texts)
    return json.dumps(value, ensure_ascii=False, indent=2)


async def run_model_eval(
    task: ModelEvalTask,
    dataset: ModelEvalDataset,
    client: httpx.AsyncClient,
    *,
    task_directory: Path,
    repeat: int = 1,
    concurrency: int = 1,
    on_trial_complete: Callable[[ModelEvalTrial], None] | None = None,
) -> ModelEvalReport:
    """Execute each input for each repeat using a caller-owned, configured client.

    Invalid templates or headers raise ValueError before any requests. Expected HTTP and
    response failures become per-trial errors. The optional callback receives each
    recorded trial in completion order. Cancellation propagates.
    """
    started_at = datetime.now(UTC)
    started = monotonic()
    if repeat < 1 or concurrency < 1:
        raise ValueError("Repeat and concurrency must be positive")
    if len({case.id for case in dataset.inputs}) != len(dataset.inputs):
        raise ValueError("Model test input IDs must be unique")
    headers = task.request.resolve_headers()
    template = _load_body_template(task_directory, task.request.body_template)
    prepared_inputs = []
    input_records = []
    for case in dataset.inputs:
        try:
            rendered = _render(template, case.variables)
        except ValueError as error:
            raise ValueError(f"Dataset {dataset.id}, input {case.id}: {error}") from error
        body = _JSON_OBJECT.validate_python(rendered)
        if body.get("stream", False) is not False:
            raise ValueError("Model tests require a non-streaming response")
        json.dumps(body, allow_nan=False)
        input_text = _input_text(task.output.type, body, case.variables)
        prepared_inputs.append((case, body, input_text))
        input_records.append(
            ModelEvalInputRecord(
                task_id=task.id,
                input_id=case.id,
                input_label=case.label,
                expected_tool=case.expected_tool,
                variables=case.variables,
                request_body=body,
            )
        )

    total = len(prepared_inputs) * repeat
    jobs = iter(range(total))
    results: dict[int, ModelEvalTrial] = {}

    async def worker() -> None:
        """Consume one request at a time and retain results by schedule index."""
        for index in jobs:
            input_index, attempt = divmod(index, repeat)
            case, body, input_text = prepared_inputs[input_index]
            trial = ModelEvalTrial(
                task_id=task.id,
                input_id=case.id,
                input_label=case.label,
                input_text=input_text,
                attempt=attempt + 1,
                expected_tool=case.expected_tool,
                status="error",
            )
            request_started = monotonic()
            try:
                response = await client.post(
                    task.request.url,
                    json=body,
                    headers=headers,
                    follow_redirects=False,
                )
                response.raise_for_status()
                trial.output = _JSON_OBJECT.validate_python(response.json())
                trial.tool_calls = _tool_names(task.output.type, trial.output)
                trial.status = "passed" if case.expected_tool in trial.tool_calls else "failed"
            except httpx.HTTPStatusError as error:
                trial.error = f"HTTP {error.response.status_code}"
            except httpx.RequestError as error:
                trial.error = type(error).__name__
            except ValueError:
                trial.error = "Invalid model response"
            finally:
                trial.duration_seconds = monotonic() - request_started
            results[index] = trial
            if on_trial_complete is not None:
                on_trial_complete(trial)

    async with asyncio.TaskGroup() as workers:
        for _ in range(min(concurrency, total)):
            workers.create_task(worker())
    trials = [results[index] for index in range(total)]
    counts = Counter(trial.status for trial in trials)
    return ModelEvalReport(
        started_at=started_at,
        duration_seconds=monotonic() - started,
        task_id=task.id,
        dataset_id=dataset.id,
        output_type=task.output.type,
        check=task.output.check,
        repeat=repeat,
        concurrency=concurrency,
        counts={status: counts[status] for status in ("passed", "failed", "error")},
        input_records=input_records,
        trials=trials,
    )
