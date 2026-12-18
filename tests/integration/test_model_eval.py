"""Exercise the model-eval CLI and batch execution with mock HTTP responses."""

import asyncio
import json
import re
from io import BytesIO
from pathlib import Path
from shutil import copytree
from threading import Thread
from zipfile import ZipFile

import httpx
import pytest
from typer.testing import CliRunner

from xeval.application.model_eval import (
    ApiType,
    ModelEvalDataset,
    ModelEvalRequest,
    ModelEvalTask,
    run_model_eval,
)
from xeval.application.queries import ModelEvalReportQuery
from xeval.cli.commands import app
from xeval.viewer.server import ReportServer


@pytest.mark.parametrize(
    ("api", "path", "output"),
    [
        ("responses", "/responses", {"output": [{"type": "function_call", "name": "weather"}]}),
        (
            "completions",
            "/chat/completions",
            {
                "choices": [
                    {
                        "message": {
                            "tool_calls": [{"type": "function", "function": {"name": "weather"}}]
                        }
                    }
                ]
            },
        ),
        ("messages", "/messages", {"content": [{"type": "tool_use", "name": "weather"}]}),
    ],
)
@pytest.mark.asyncio
async def test_model_eval_batch(
    api: ApiType, path: str, output: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test provider contracts, header overrides, concurrency and ordered outcomes."""
    monkeypatch.setenv("MODEL_GATEWAY_HEADER", "Bearer gateway-test-key")
    schema = {
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
    }
    function = {
        "name": "weather",
        "description": "Look up the weather in a city.",
        "parameters": "{{ schema }}",
    }
    template = {"model": "test-model", "temperature": "{{ temperature }}"}
    prompt = "Look up {{ city }}"
    messages = [{"role": "user", "content": prompt}]
    if api == "responses":
        template.update(
            input=prompt, tools=[{"type": "function", **function}], max_output_tokens=128
        )
    elif api == "completions":
        template.update(
            messages=messages,
            tools=[{"type": "function", "function": function}],
            max_completion_tokens=128,
        )
    else:
        template.update(
            messages=messages,
            tools=[
                {
                    "name": "weather",
                    "description": function["description"],
                    "input_schema": "{{ schema }}",
                }
            ],
            max_tokens=128,
        )
    (tmp_path / "request.json").write_text(json.dumps(template), encoding="utf-8")
    task = ModelEvalTask.model_validate(
        {
            "kind": "model-eval",
            "id": "weather",
            "request": {
                "url": "https://model.test/v1" + path,
                "body_template": "request.json",
                "headers": {
                    "X-Gateway-Route": "weather",
                    "Authorization": {"env": "MODEL_GATEWAY_HEADER"},
                },
            },
            "output": {"type": api, "check": "tool_call"},
        }
    )
    dataset = ModelEvalDataset.model_validate(
        {
            "id": "cities",
            "inputs": [
                {
                    "id": city,
                    "variables": {"schema": schema, "temperature": 0.2, "city": city},
                    "expected_tool": expected,
                }
                for city, expected in [("a", "weather"), ("b", "other"), ("c", "weather")]
            ],
        }
    )
    active = peak = 0
    ready = asyncio.Event()

    async def respond(request: httpx.Request) -> httpx.Response:
        """Overlap the first requests and vary HTTP results by input."""
        nonlocal active, peak
        assert str(request.url) == "https://model.test/v1" + path
        assert request.headers["x-gateway-route"] == "weather"
        assert request.headers.get_list("authorization") == ["Bearer gateway-test-key"]
        assert request.headers["x-client"] == "evaluation"
        body = json.loads(request.content)
        assert request.headers["content-type"] == "application/json"
        assert body["model"] == "test-model"
        assert body["temperature"] == 0.2
        if api == "responses":
            assert body["tools"][0]["parameters"] == schema
            assert body["max_output_tokens"] == 128
            content = body["input"]
        else:
            content = body["messages"][0]["content"]
            if api == "completions":
                assert body["tools"][0]["function"]["parameters"] == schema
                assert body["max_completion_tokens"] == 128
            else:
                assert body["tools"][0]["input_schema"] == schema
                assert body["max_tokens"] == 128
        assert content in {"Look up a", "Look up b", "Look up c"}
        active += 1
        peak = max(peak, active)
        if active == 2:
            ready.set()
        await asyncio.wait_for(ready.wait(), timeout=1)
        active -= 1
        if content == "Look up c":
            return httpx.Response(429)
        return httpx.Response(200, json=output)

    async with httpx.AsyncClient(
        base_url="https://model.test/v1",
        headers={"authorization": "Bearer default-key", "X-Client": "evaluation"},
        transport=httpx.MockTransport(respond),
    ) as client:
        report = await run_model_eval(
            task, dataset, client, task_directory=tmp_path, repeat=2, concurrency=2
        )

    assert "gateway-test-key" not in report.model_dump_json()
    assert "headers" not in task.request.model_dump()
    assert report.dataset_id == "cities"
    assert report.output_type == api
    assert peak == 2
    assert report.counts == {"passed": 2, "failed": 2, "error": 2}
    assert len(report.input_records) == 3
    assert [record.input_id for record in report.input_records] == ["a", "b", "c"]
    assert all(record.request_body is not None for record in report.input_records)
    assert [(trial.input_id, trial.attempt) for trial in report.trials] == [
        (city, attempt) for city in "abc" for attempt in (1, 2)
    ]
    assert [trial.input_text for trial in report.trials] == [
        f"Look up {city}" for city in "abc" for _ in range(2)
    ]
    report_file = tmp_path / "report.json"
    report_file.write_text(report.model_dump_json(), encoding="utf-8")
    query = ModelEvalReportQuery(report_file)
    for status, city in (("passed", "a"), ("failed", "b"), ("error", "c")):
        filtered = query.view(offset=1, limit=1, status=status)
        assert filtered["overall"]["total"] == 6
        assert filtered["trials"]["total"] == 2
        (trial,) = filtered["trials"]["items"]
        assert (trial["input_id"], trial["attempt"]) == (city, 2)
    searched = query.view(search="LOOK UP B", column="input", status="failed")
    assert searched["trials"]["total"] == 2
    assert query.view(search="Look up b", status="passed")["trials"]["total"] == 0
    assert report.trials[0].output == output
    assert report.trials[0].tool_calls == ["weather"]
    assert report.trials[2].status == "failed"
    assert report.trials[2].tool_calls == ["weather"]
    assert report.trials[-1].error == "HTTP 429"


def test_model_eval_cli_reports_failed_output(monkeypatch, tmp_path: Path) -> None:
    """Invoke the public CLI with the example task and a mocked missing tool call."""
    original_client = httpx.AsyncClient

    def respond(request: httpx.Request) -> httpx.Response:
        """Verify authentication and return text mentioning the tool name."""
        assert request.headers["authorization"] == "Bearer test-key"
        body = json.loads(request.content)
        assert body["temperature"] == 0
        assert body["tools"][0]["function"]["parameters"]["required"] == ["city"]
        return httpx.Response(200, json={"choices": [{"message": {"content": "get_weather"}}]})

    def client(**options):
        """Keep CLI client settings while replacing the transport."""
        return original_client(**options, transport=httpx.MockTransport(respond))

    monkeypatch.setattr("xeval.cli.model_eval.httpx.AsyncClient", client)
    monkeypatch.setenv("OPENAI_API_KEY", "unused-default-key")
    monkeypatch.setenv("MODEL_GATEWAY_AUTHORIZATION", "Bearer test-key")
    output = tmp_path / "report.json"
    excel = tmp_path / "report.xlsx"
    result = CliRunner().invoke(
        app,
        [
            "model-eval",
            "--task",
            "examples/model-evals/weather-tool/task.yaml",
            "--dataset",
            "examples/model-evals/weather-tool/dataset.yaml",
            "--repeat",
            "1",
            "--output",
            str(output),
            "--excel",
            str(excel),
        ],
        env={"FORCE_COLOR": "1", "TERM": "xterm", "COLUMNS": "120"},
    )
    assert result.exit_code == 1, result.output
    assert "1/1" in result.stderr
    assert "What is the current weather in Shanghai?" in result.stderr
    assert json.loads(output.read_text())["counts"] == {"passed": 0, "failed": 1, "error": 0}
    _check_workbook(excel.read_bytes())

    discovered = tmp_path / "saved" / "weather.json"
    discovered.parent.mkdir()
    discovered.write_bytes(output.read_bytes())
    legacy = tmp_path / "20251001T123456.123456Z-1234abcd" / "report.json"
    legacy.parent.mkdir()
    legacy_data = json.loads(output.read_bytes())
    legacy_data.pop("started_at")
    legacy_data.pop("duration_seconds")
    for trial in legacy_data["trials"]:
        trial.pop("duration_seconds")
        trial.pop("task_id")
        trial.pop("input_label")
        trial.pop("input_text")
    legacy.write_text(json.dumps(legacy_data), encoding="utf-8")
    (tmp_path / "unrelated.json").write_text("{}", encoding="utf-8")
    with ReportServer(tmp_path, 0, model_eval_report=ModelEvalReportQuery(output)) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            with httpx.Client(base_url=server.url, trust_env=False) as browser:
                assert 'id="report-app"' in browser.get("/").raise_for_status().text
                assert "Model evaluations" in browser.get("/dashboard.js").raise_for_status().text
                assert browser.get("/api/reports").raise_for_status().json()["total"] == 0
                catalog = browser.get("/api/model-evals").raise_for_status().json()["items"]
                assert [entry["report"] for entry in catalog] == [
                    "@selected",
                    "saved/weather.json",
                    "20251001T123456.123456Z-1234abcd/report.json",
                ]
                assert all(entry["pass_rate"] == 0.0 for entry in catalog)
                assert catalog[0]["started_at"].endswith("+00:00")
                assert catalog[2]["started_at"] == "2025-10-01T12:34:56.123456+00:00"
                params = {"report": "saved/weather.json"}
                data = browser.get("/api/model-eval", params=params).raise_for_status().json()
                assert (
                    browser.get("/api/model-eval", params={"report": "../out.json"}).status_code
                    == 403
                )
                assert browser.get("/api/model-eval").raise_for_status().json() == data
                assert data["overall"]["total"] == 1
                assert data["overall"]["failed"] == 1
                assert data["overall"]["pass_rate"] == 0
                assert data["overall"]["timed"] == 1
                assert data["overall"]["average_seconds"] >= 0
                assert data["overall"]["average_seconds"] == data["overall"]["p95_seconds"]
                assert data["tasks"][0]["task_id"] == "weather-tool"
                historical = (
                    browser.get(
                        "/api/model-eval",
                        params={"report": "20251001T123456.123456Z-1234abcd/report.json"},
                    )
                    .raise_for_status()
                    .json()
                )
                assert historical["trials"]["items"][0]["task_id"] == "weather-tool"
                assert historical["inputs"][0]["input_label"] is None
                assert historical["overall"]["average_seconds"] is None
                filtered = (
                    browser.get(
                        "/api/model-eval",
                        params={**params, "column": "output", "search": "weather"},
                    )
                    .raise_for_status()
                    .json()
                )
                assert filtered["trials"]["total"] == 1
                filtered = (
                    browser.get(
                        "/api/model-eval",
                        params={**params, "column": "status", "search": "weather"},
                    )
                    .raise_for_status()
                    .json()
                )
                assert filtered["trials"]["total"] == 0
                assert filtered["overall"]["total"] == 1
                assert [item["input_id"] for item in data["inputs"]] == ["shanghai"]
                assert data["inputs"][0]["input_label"] == "Shanghai weather"
                assert data["trials"]["items"][0]["input_label"] == "Shanghai weather"
                filtered = (
                    browser.get(
                        "/api/model-eval",
                        params={**params, "column": "label", "search": "SHANGHAI WEATHER"},
                    )
                    .raise_for_status()
                    .json()
                )
                assert filtered["trials"]["total"] == 1
                scoped = (
                    browser.get(
                        "/api/model-eval",
                        params={**params, "task_id": "weather-tool", "input_id": "shanghai"},
                    )
                    .raise_for_status()
                    .json()
                )
                assert scoped["trials"]["total"] == 1
                assert (
                    browser.get(
                        "/api/model-eval",
                        params={**params, "task_id": "weather-tool", "input_id": "other"},
                    )
                    .raise_for_status()
                    .json()["trials"]["total"]
                    == 0
                )
                assert data["variable_columns"] == ["model", "temperature", "prompt"]
                assert "output" not in data["trials"]["items"][0]
                assert "request_body" not in data["inputs"][0]
                assert data["trials"]["items"][0]["has_output"] is True
                assert data["trials"]["items"][0]["has_request_body"] is True
                assert data["inputs"][0]["has_request_body"] is True
                assert data["inputs"][0]["variables"]["model"] == "example-model"
                detail = (
                    browser.get(
                        "/api/model-eval-detail",
                        params={
                            **params,
                            "task_id": "weather-tool",
                            "input_id": "shanghai",
                            "attempt": "1",
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                assert (
                    detail["trial"]["output"]["choices"][0]["message"]["content"] == "get_weather"
                )
                assert detail["request_body"]["model"] == "example-model"
                assert detail["variables"]["model"] == "example-model"
                assert browser.get("/api/model-eval-detail", params=params).status_code == 400
                assert (
                    browser.get(
                        "/api/model-eval-detail",
                        params={**params, "task_id": "weather-tool", "input_id": "missing"},
                    ).status_code
                    == 404
                )
                assert browser.get("/api/model-eval?offset=1").json()["trials"]["offset"] == 1
                assert browser.get("/api/model-eval?offset=-1").status_code == 400
                download = browser.get("/api/model-eval.xlsx", params=params).raise_for_status()
                assert (
                    download.headers["content-disposition"]
                    == 'attachment; filename="model-eval.xlsx"'
                )
                _check_workbook(download.content)
        finally:
            server.shutdown()
            thread.join()


def test_run_dispatches_model_tasks_into_timestamped_batches(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Use run's default dataset and prove subsequent runs preserve prior reports."""
    original_client = httpx.AsyncClient

    def respond(request: httpx.Request) -> httpx.Response:
        """Return a matching Chat Completions tool call."""
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {"type": "function", "function": {"name": "get_weather"}}
                            ]
                        }
                    }
                ]
            },
        )

    def client(**options: object) -> httpx.AsyncClient:
        """Route the CLI's model client through the in-process provider."""
        return original_client(**options, transport=httpx.MockTransport(respond))

    monkeypatch.setattr("xeval.cli.model_eval.httpx.AsyncClient", client)
    monkeypatch.setenv("MODEL_GATEWAY_AUTHORIZATION", "Bearer test-key")
    source = Path("examples/model-evals/weather-tool")
    output = tmp_path / "runs"
    alternate = tmp_path / "alternate.yaml"
    alternate.write_text(
        (source / "dataset.yaml").read_text().replace("id: weather-prompts", "id: alternate"),
        encoding="utf-8",
    )
    runner = CliRunner()
    first = runner.invoke(
        app,
        [
            "run",
            "--task",
            str(source),
            "--output",
            str(output),
            "--json",
        ],
    )
    assert first.exit_code == 0, first.output
    assert json.loads(first.stdout)["dataset_id"] == "weather-prompts"
    (first_path,) = output.glob("*/report.json")
    first_body = first_path.read_bytes()

    second = runner.invoke(
        app,
        [
            "run",
            "--task",
            str(source / "task.yaml"),
            "--dataset",
            str(alternate),
            "--repeat",
            "2",
            "--concurrency",
            "2",
            "--output",
            str(output),
            "--json",
        ],
    )
    assert second.exit_code == 0, second.output
    assert json.loads(second.stdout)["counts"]["passed"] == 2
    reports = sorted(output.glob("*/report.json"))
    assert len(reports) == 2
    assert reports[0] == first_path
    assert reports[0].read_bytes() == first_body
    assert json.loads(reports[1].read_bytes())["dataset_id"] == "alternate"
    assert all(
        re.fullmatch(r"[0-9]{8}T[0-9]{6}\.[0-9]{6}Z-[0-9a-f]{8}", path.parent.name)
        for path in reports
    )

    group = tmp_path / "task-group"
    for identifier in ("first-model", "second-model"):
        package = group / identifier
        copytree(source, package)
        manifest = package / "task.yaml"
        manifest.write_text(
            manifest.read_text().replace("id: weather-tool", f"id: {identifier}"),
            encoding="utf-8",
        )
    grouped = runner.invoke(
        app,
        ["run", "--task", str(group), "--output", str(output), "--json"],
        env={"FORCE_COLOR": "1", "TERM": "xterm", "COLUMNS": "120"},
    )
    assert grouped.exit_code == 0, grouped.output
    assert "2/2" in grouped.stderr
    combined = json.loads(grouped.stdout)
    assert combined["counts"]["passed"] == 2
    assert all(trial["duration_seconds"] >= 0 for trial in combined["trials"])
    assert [trial["task_id"] for trial in combined["trials"]] == ["first-model", "second-model"]
    query = ModelEvalReportQuery(sorted(output.glob("*/report.json"))[-1])
    view = query.view(limit=1, search="second", column="task")
    assert [task["task_id"] for task in view["tasks"]] == ["first-model", "second-model"]
    assert len(view["inputs"]) == 2
    assert view["trials"]["total"] == 1
    assert view["trials"]["items"][0]["task_id"] == "second-model"
    scoped = query.view(task_id="first-model", input_id="shanghai")
    assert scoped["trials"]["total"] == 1
    assert scoped["trials"]["items"][0]["task_id"] == "first-model"
    assert scoped["trials"]["items"][0]["input_id"] == "shanghai"
    assert query.view(task_id="first-model", input_id="missing")["trials"]["total"] == 0


def _check_workbook(content: bytes) -> None:
    """Verify the generated Excel package contains statistics and trial output."""
    with ZipFile(BytesIO(content)) as workbook:
        sheets = workbook.read("xl/workbook.xml").decode()
        for name in ("Summary", "Tasks", "Inputs", "Trials", "Responses"):
            assert f'name="{name}"' in sheets
        summary = workbook.read("xl/worksheets/sheet1.xml").decode()
        assert '<c r="B10"><v>1</v></c>' in summary
        assert '<c r="B12" s="2"><v>0</v></c>' in summary
        strings = workbook.read("xl/sharedStrings.xml").decode()
        assert "get_weather" in strings
        assert "shanghai" in strings
        assert "Shanghai weather" in strings
        assert "What is the current weather in Shanghai?" in strings


@pytest.mark.asyncio
async def test_invalid_template_prevents_all_requests(tmp_path: Path) -> None:
    """Validate later inputs before sending any earlier request."""
    (tmp_path / "request.json").write_text('{"input": "{{ city.name }}"}', encoding="utf-8")
    task = ModelEvalTask.model_validate(
        {
            "kind": "model-eval",
            "id": "weather",
            "request": {
                "url": "https://model.test/v1/responses",
                "body_template": "request.json",
            },
            "output": {"type": "responses", "check": "tool_call"},
        }
    )
    dataset = ModelEvalDataset.model_validate(
        {
            "id": "cities",
            "inputs": [
                {
                    "id": "ready",
                    "variables": {"city": {"name": "Shanghai"}},
                    "expected_tool": "weather",
                },
                {"id": "missing", "variables": {}, "expected_tool": "weather"},
            ],
        }
    )

    def unexpected_request(request: httpx.Request) -> httpx.Response:
        """Fail if validation allows any request to reach the transport."""
        pytest.fail(f"Unexpected HTTP request to {request.url.path}")

    async with httpx.AsyncClient(
        base_url="https://model.test/v1", transport=httpx.MockTransport(unexpected_request)
    ) as client:
        with pytest.raises(ValueError, match=r"Missing template variable: city\.name"):
            await run_model_eval(task, dataset, client, task_directory=tmp_path)


def test_model_eval_missing_header_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MISSING_MODEL_GATEWAY_HEADER", raising=False)
    request = ModelEvalRequest.model_validate(
        {
            "url": "https://model.test/v1/responses",
            "body_template": "request.json",
            "headers": {"X-Gateway-Key": {"env": "MISSING_MODEL_GATEWAY_HEADER"}},
        }
    )
    with pytest.raises(ValueError, match="MISSING_MODEL_GATEWAY_HEADER"):
        request.resolve_headers()


def test_progress_input_preview_normalizes_and_truncates() -> None:
    from xeval.application.model_eval import ModelEvalTrial
    from xeval.cli.model_eval import _progress_input_preview

    def make_trial(
        input_text: str | None, input_label: str | None = "Label", input_id: str = "case-1"
    ) -> ModelEvalTrial:
        """Create a minimal trial fixture for progress preview formatting."""
        return ModelEvalTrial(
            input_id=input_id,
            input_label=input_label,
            input_text=input_text,
            attempt=1,
            status="passed",
            expected_tool="get_weather",
        )

    assert _progress_input_preview(make_trial("  line one\n\tline two  ")) == "line one line two"
    assert _progress_input_preview(make_trial("   ", input_label="Short label")) == "Short label"
    assert _progress_input_preview(make_trial(None, input_label=None)) == "case-1"

    truncated = _progress_input_preview(make_trial("a" * 80), max_width=20)
    assert truncated == ("a" * 19) + "\u2026"

    cjk_truncated = _progress_input_preview(
        make_trial("请帮我查询一下明天上海浦东新区的天气情况"), max_width=15
    )
    assert cjk_truncated == "请帮我查询一下\u2026"


@pytest.mark.asyncio
async def test_input_text_keeps_only_dataset_prompt_without_system_messages(
    tmp_path: Path,
) -> None:
    """Ensure reports record only the dataset prompt, excluding template system messages."""
    (tmp_path / "request.json").write_text(
        json.dumps(
            {
                "model": "test-model",
                "messages": [
                    {"role": "system", "content": "Long system instructions not from dataset."},
                    {"role": "user", "content": "Prefix: {{ prompt }}"},
                ],
            }
        ),
        encoding="utf-8",
    )
    task = ModelEvalTask.model_validate(
        {
            "kind": "model-eval",
            "id": "system-prompt-test",
            "request": {
                "url": "https://model.test/v1/chat/completions",
                "body_template": "request.json",
            },
            "output": {"type": "completions", "check": "tool_call"},
        }
    )
    dataset = ModelEvalDataset.model_validate(
        {
            "id": "prompts",
            "inputs": [
                {
                    "id": "case-1",
                    "variables": {"prompt": "Check Shanghai weather"},
                    "expected_tool": "get_weather",
                }
            ],
        }
    )

    def respond(request: httpx.Request) -> httpx.Response:
        """Return a matching tool call response."""
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {"type": "function", "function": {"name": "get_weather"}}
                            ]
                        }
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        report = await run_model_eval(task, dataset, client, task_directory=tmp_path)

    assert report.trials[0].input_text == "Check Shanghai weather"
    assert "system instructions" not in (report.trials[0].input_text or "")
