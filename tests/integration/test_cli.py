import json
import tomllib
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import yaml
from typer.testing import CliRunner, Result

from tests.config_helpers import toml_text
from xeval.cli import app


def _files(tmp_path: Path, assertions: list[dict]) -> tuple[Path, Path]:
    """Write a task, unified TOML config with test credentials."""
    task = tmp_path / "task.yaml"
    task.write_text(
        yaml.safe_dump(
            {
                "id": "contacts",
                "name": "Contact lookup",
                "input": {"turns": [{"prompt": "张三"}]},
                "graders": [{"id": "default", "type": "code", "assertions": assertions}]
                if assertions
                else [],
            }
        ),
        encoding="utf-8",
    )
    config = tmp_path / "xeval.toml"
    config.write_text(
        toml_text(
            {
                "agent": {
                    "adapter": "xagent",
                    "base_url": "https://agent.test",
                    "auth": {"id_token": "private-token"},
                }
            }
        )
    )
    return task, config


def _transport(
    monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]
) -> None:
    """Replace only HTTP transport while exercising the complete CLI path."""
    client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        "xeval.adapters.http.httpx.AsyncClient",
        lambda **kwargs: client(transport=transport, **kwargs),
    )


def _invoke(task: Path, config_path: Path, output: Path, repeat: int = 1) -> Result:
    """Invoke the CLI with explicit task, configuration, output, and repeat settings."""
    return CliRunner().invoke(
        app,
        [
            "run",
            "--json",
            "--task",
            str(task),
            "--config",
            str(config_path),
            "--output",
            str(output),
            "--repeat",
            str(repeat),
        ],
    )


def _sse(*events: dict) -> str:
    """Encode fixture events as SSE frames without opening a connection."""
    return "".join(
        "data: " + json.dumps(event, ensure_ascii=False) + "\r\n\r\n" for event in events
    )


def test_cli_repeats_collects_original_events_and_links_static_verdicts(tmp_path, monkeypatch):
    task, config_path = _files(
        tmp_path,
        [
            {
                "kind": "tool_called",
                "name": "Calls directory search",
                "config": {"tool": "oa-search"},
            },
            {
                "kind": "event",
                "name": "Routes to the selected agent",
                "config": {
                    "where": {"kind": {"equals": "handoff"}},
                    "require": {
                        "source_agent": {"exists": True, "type": "string", "equals": "planner"},
                        "target_agent": {"exists": True, "non_empty": True},
                    },
                },
            },
        ],
    )
    sessions, sends, streams = [], [], []

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve fresh sessions and tool/handoff evidence for each Trial."""
        assert request.headers["id-token"] == "private-token"
        if request.url.path.endswith("/sessionId"):
            session = f"session-{len(sessions) + 1}"
            sessions.append(session)
            return httpx.Response(
                200, json={"returnCode": "SUC0000", "data": {"sessionId": session}}
            )
        if request.method == "POST":
            payload = json.loads(request.content)
            sends.append(payload)
            return httpx.Response(200, json={"returnCode": "SUC0000", "data": {}})
        session = request.url.path.split("/")[-2]
        streams.append(session)
        return httpx.Response(
            200,
            text=_sse(
                {"type": "end"},
                {"type": "toolUsed", "tool": "oa-search", "eventId": "1", "toolUseId": "c1"},
                {"eventId": "2", "type": "handoff", "from": "planner", "to": "search"},
                {"type": "contactCard", "content": "张三：10086", "eventId": "3"},
                {
                    "type": "end",
                    "eventId": "4",
                    "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
                },
            ),
            headers={"Content-Type": "text/event-stream"},
        )

    _transport(monkeypatch, handler)
    output = tmp_path / "results"
    result = _invoke(task, config_path, output, repeat=2)
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)
    assert all(trial["task_name"] == "Contact lookup" for trial in summary["trials"])
    assert [item["name"] for item in summary["trials"][0]["grades"][0]["assertions"]] == [
        "Calls directory search",
        "Routes to the selected agent",
    ]
    assert "report_html" not in summary
    assert not list(output.rglob("*.html"))
    assert summary["token_usage"]["total_tokens"] == 240
    assert summary["task_token_usage"]["contacts"]["total_tokens"] == 240
    assert all(trial["token_usage"]["total_tokens"] == 120 for trial in summary["trials"])
    assert summary["planned"] == summary["started"] == summary["passed"] == 2
    assert summary["pass_rate"] == 1
    assert sessions == streams == ["session-1", "session-2"]
    assert [p["data"]["contents"] for p in sends] == [
        [{"type": "text", "value": "张三"}],
        [{"type": "text", "value": "张三"}],
    ]
    assert len({p["data"]["feUserInputMessageId"] for p in sends}) == 2
    directory = Path(summary["directory"])
    assert json.loads((directory / "summary.json").read_text()) == summary
    for trial in summary["trials"]:
        trial_dir = directory / trial["trial_id"]
        records = [
            json.loads(line) for line in (trial_dir / "evidence.jsonl").read_text().splitlines()
        ]
        assert len(records) == 5
        assert records[0]["raw"] == 'data: {"type": "end"}\r\n\r\n'
        assert records[2]["data"]["from"] == "planner"
        ids = {record["id"] for record in records}
        assert all(set(v["evidence_ids"]) <= ids for v in trial["grades"][0]["assertions"])
        assert all(v["status"] == "passed" for v in trial["grades"][0]["assertions"])
        assert "private-token" not in (trial_dir / "config.json").read_text()
        assert json.loads((trial_dir / "result.json").read_text()) == trial


@pytest.mark.parametrize("invalid", ["unknown: true\n", "repeat: 0\n"])
def test_cli_preflight_rejects_invalid_task_without_http(tmp_path, monkeypatch, invalid):
    task, config_path = _files(tmp_path, [])
    task.write_text(task.read_text() + invalid)
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Reject transport use after a local task validation failure."""
        requests.append(request)
        raise AssertionError("invalid task must not contact the agent")

    _transport(monkeypatch, handler)
    output = tmp_path / "results"
    result = _invoke(task, config_path, output)
    assert result.exit_code == 2
    assert requests == []
    assert sorted(p.name for p in output.iterdir()) == ["run.log"]
    log = (output / "run.log").read_text()
    assert "Evaluation interrupted or failed" in log
    assert "ConfigurationError" in log


def test_cli_send_rejection_continues_remaining_repetitions(tmp_path, monkeypatch):
    task, config_path = _files(tmp_path, [{"kind": "tool_called", "config": {"tool": "oa-search"}}])
    sessions, requests = [], []

    def handler(request: httpx.Request) -> httpx.Response:
        """Reject the first send and let later repetitions complete."""
        requests.append(request)
        if request.url.path.endswith("/sessionId"):
            session = f"s{len(sessions)}"
            sessions.append(session)
            return httpx.Response(
                200, json={"returnCode": "SUC0000", "data": {"sessionId": session}}
            )
        if request.method == "POST":
            payload = json.loads(request.content)
            if payload["type"] == "stopSession":
                return httpx.Response(200, json={"success": True})
            if payload["sessionId"] == "s0":
                return httpx.Response(
                    200, json={"returnCode": "ERR0004", "message": "private-token"}
                )
            return httpx.Response(200, json={"returnCode": "SUC0000", "data": {}})
        return httpx.Response(
            200,
            text=_sse(
                {"type": "toolUsed", "tool": "oa-search", "eventId": "1"},
                {"type": "end", "eventId": "2"},
            ),
        )

    _transport(monkeypatch, handler)
    result = _invoke(task, config_path, tmp_path / "results", repeat=2)
    assert result.exit_code == 1
    assert "private-token" not in result.output
    summary = json.loads(result.stdout)
    assert summary["planned"] == summary["started"] == 2
    assert summary["passed"] == 1
    assert summary["pass_rate"] == 0.5
    assert [trial["execution_status"] for trial in summary["trials"]] == ["error", "completed"]
    assert summary["trials"][0]["stop_result"] == "requested"
    assert len([r for r in requests if r.method == "GET"]) == 1


@pytest.mark.parametrize(
    ("terminal", "exit_code", "execution", "started"),
    [
        ({"type": "end", "eventId": "2", "error": "failure"}, 1, "error", 2),
        ({"type": "end", "eventId": "2", "stopReason": "cancelled"}, 130, "cancelled", 1),
    ],
)
def test_cli_terminal_errors_and_cancellation_never_count_as_passed(
    tmp_path, monkeypatch, terminal, exit_code, execution, started
):
    task, config_path = _files(tmp_path, [{"kind": "tool_called", "config": {"tool": "oa-search"}}])
    count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        """Emit a tool call followed by the parametrized terminal event."""
        nonlocal count
        if request.url.path.endswith("/sessionId"):
            count += 1
            return httpx.Response(
                200, json={"returnCode": "SUC0000", "data": {"sessionId": str(count)}}
            )
        if request.method == "POST":
            return httpx.Response(200, json={"success": True})
        return httpx.Response(
            200,
            text=_sse({"type": "toolUsed", "tool": "oa-search", "eventId": "1"}, terminal),
        )

    _transport(monkeypatch, handler)
    result = _invoke(task, config_path, tmp_path / "results", repeat=2)
    assert result.exit_code == exit_code, result.output
    summary = json.loads(result.output)
    assert summary["started"] == started
    assert summary["passed"] == 0
    assert summary["execution"] == {execution: started}
    assert all(
        trial["grades"][0]["assertions"][0]["status"] == "passed" for trial in summary["trials"]
    )
    assert all(trial["evaluation_status"] != "passed" for trial in summary["trials"])


def test_cli_reconnect_exhaustion_keeps_evidence_and_marks_unknown(tmp_path, monkeypatch):
    task, config_path = _files(tmp_path, [{"kind": "tool_called", "config": {"tool": "oa-search"}}])
    streams, sends = [], []

    def handler(request: httpx.Request) -> httpx.Response:
        """Replay nonterminal evidence until reconnection is exhausted."""
        if request.url.path.endswith("/sessionId"):
            return httpx.Response(200, json={"returnCode": "SUC0000", "data": {"sessionId": "s1"}})
        if request.method == "POST":
            sends.append(json.loads(request.content))
            return httpx.Response(200, json={"success": True})
        streams.append(request.headers.get("Last-Event-ID"))
        return httpx.Response(
            200, text=_sse({"type": "chat", "content": "working", "eventId": "1"})
        )

    _transport(monkeypatch, handler)
    result = _invoke(task, config_path, tmp_path / "results")
    assert result.exit_code == 1, result.output
    summary = json.loads(result.stdout)
    trial = summary["trials"][0]
    assert trial["execution_status"] == "error"
    assert trial["evaluation_status"] == "indeterminate"
    assert streams == [None, "1", "1", "1"]
    assert [p["type"] for p in sends] == ["userInput", "stopSession"]
    trial_dir = Path(summary["directory"]) / trial["trial_id"]
    assert len((trial_dir / "evidence.jsonl").read_text().splitlines()) == 4
    assert len((trial_dir / "events.jsonl").read_text().splitlines()) == 1


def test_cli_explicit_approval_uses_captured_identifier_and_preserves_request(
    tmp_path, monkeypatch
):
    task, config_path = _files(
        tmp_path,
        [
            {
                "kind": "event",
                "config": {"require": {"interaction_type": {"equals": "approvalRequest"}}},
            }
        ],
    )
    definition = yaml.safe_load(task.read_text())
    definition["interactions"] = [
        {
            "event_type": "approvalRequest",
            "where": {"input.approval_type": {"equals": "tool"}},
            "response": {"decision": "allow"},
        }
    ]
    task.write_text(yaml.safe_dump(definition))
    posts = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve an approval request and record the configured response."""
        if request.url.path.endswith("/sessionId"):
            return httpx.Response(
                200, json={"returnCode": "SUC0000", "data": {"sessionId": "fresh"}}
            )
        if request.method == "POST":
            posts.append(json.loads(request.content))
            return httpx.Response(200, json={"success": True})
        return httpx.Response(
            200,
            text=_sse(
                {
                    "type": "approvalRequest",
                    "eventId": "1",
                    "interactionId": "approval-1",
                    "approvalType": "tool",
                    "options": [{"optionId": "allow", "label": "Allow"}],
                    "active": True,
                },
                {"type": "end", "eventId": "2"},
            ),
        )

    _transport(monkeypatch, handler)
    result = _invoke(task, config_path, tmp_path / "results")
    assert result.exit_code == 0, result.output
    assert [p["type"] for p in posts] == ["userInput", "resolveApproval"]
    response = posts[1]
    assert response["sessionId"] == "fresh"
    assert response["data"]["interactionId"] == "approval-1"
    assert response["data"]["decision"] == "allow"
    assert response["data"]["clientRequestId"]
    summary = json.loads(result.output)
    trial = summary["trials"][0]
    evidence = Path(summary["directory"]) / trial["trial_id"] / "evidence.jsonl"
    assert "approval-1" in evidence.read_text()
    assert trial["grades"][0]["assertions"][0]["evidence_ids"]


def test_run_defaults_to_current_working_directory_xeval(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    task, config_path = _files(tmp_path, [])

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve a complete isolated Trial to exercise the default output directory."""
        if request.url.path.endswith("/sessionId"):
            return httpx.Response(200, json={"returnCode": "SUC0000", "data": {"sessionId": "s"}})
        if request.method == "POST":
            return httpx.Response(200, json={"success": True})
        return httpx.Response(200, text=_sse({"type": "end", "eventId": "end"}))

    _transport(monkeypatch, handler)
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--task",
            str(task),
            "--config",
            str(config_path),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)
    assert Path(summary["directory"]).parent == Path(".xeval")
    assert "report_html" not in summary
    assert not list(Path(".xeval").rglob("*.html"))
    assert not Path("results").exists()


def test_workstation_profile_uses_send_response_session_for_every_trial(tmp_path, monkeypatch):
    task, config_path = _files(tmp_path, [{"kind": "tool_called", "config": {"tool": "oa-search"}}])
    profile = tmp_path / "xeval.toml"
    profile.write_text(
        toml_text(
            {
                "agent": {
                    "adapter": "xagent-workstation",
                    "base_url": "https://workstation",
                    "auth": {"id_token": "private-token"},
                    "http": {"headers": {"x-scope": "common"}},
                    "send": {"headers": {"x-scope": "send", "oac-id-token": "oac-private"}},
                    "options": {"memory_level": "enable", "reasoning_effort": "on"},
                }
            }
        )
    )
    inputs, streams = [], []

    def handler(request: httpx.Request) -> httpx.Response:
        """Create sessions only on message acceptance, then emit terminal evidence."""
        assert request.headers["id-token"] == "private-token"
        if request.method == "POST":
            assert request.url.path == "/service_api/api/v1/workstationMng/sendMessages"
            assert request.headers["x-scope"] == "send"
            assert request.headers["oac-id-token"] == "oac-private"
            payload = json.loads(request.content)
            inputs.append(payload)
            assert payload["sessionId"] == payload["data"]["sessionId"] == ""
            assert payload["data"]["contents"] == [{"type": "text", "value": "张三"}]
            assert payload["data"]["memoryLevel"] == "enable"
            assert payload["data"]["sessionParams"]["memoryLevel"] == "enable"
            assert payload["origin"] == "x-web-workstation"
            return httpx.Response(
                200,
                json={
                    "returnCode": "SUC0000",
                    "data": {
                        "sessionId": f"returned-{len(inputs)}",
                        "conversationId": f"conversation-{len(inputs)}",
                        "queuePosition": 0,
                    },
                },
            )
        assert request.headers["x-scope"] == "common"
        assert "oac-id-token" not in request.headers
        session = request.url.path.split("/")[-2]
        streams.append(session)
        return httpx.Response(
            200,
            text=_sse(
                {"type": "toolUsed", "tool": "oa-search", "eventId": "1"},
                {"type": "end", "eventId": "2"},
            ),
        )

    _transport(monkeypatch, handler)
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--task",
            str(task),
            "--config",
            str(profile),
            "--output",
            str(tmp_path / "results"),
            "--repeat",
            "2",
            "--concurrency",
            "2",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)
    assert summary["passed"] == 2
    assert set(streams) == {"returned-1", "returned-2"}
    assert {r["session_id"] for r in summary["trials"]} == set(streams)
    assert len({p["data"]["feUserInputMessageId"] for p in inputs}) == 2
    for trial in summary["trials"]:
        snapshot = (Path(summary["directory"]) / trial["trial_id"] / "config.json").read_text()
        assert "private-token" not in snapshot
        assert "oac-private" not in snapshot


def test_workstation_missing_session_fails_without_stream_or_empty_stop(tmp_path, monkeypatch):
    task, config_path = _files(tmp_path, [])
    profile = tmp_path / "xeval.toml"
    profile.write_text(
        toml_text(
            {
                "agent": {
                    "adapter": "xagent-workstation",
                    "base_url": "https://workstation",
                    "auth": {"id_token": "private-token"},
                }
            }
        )
    )
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Accept without a session to exercise uncertain remote task ownership."""
        requests.append(request)
        return httpx.Response(200, json={"returnCode": "SUC0000", "data": {"queuePosition": 0}})

    _transport(monkeypatch, handler)
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--task",
            str(task),
            "--config",
            str(profile),
            "--output",
            str(tmp_path / "results"),
            "--json",
        ],
    )
    assert result.exit_code == 1
    trial = json.loads(result.stdout)["trials"][0]
    assert trial["session_id"] is None
    assert trial["execution_status"] == "error"
    assert trial["stop_result"] is None
    assert len(requests) == 1


def test_missing_default_config_does_not_fall_back_to_other_files(tmp_path, monkeypatch):
    task, config_path = _files(tmp_path, [])
    monkeypatch.chdir(tmp_path)
    config_path.rename(tmp_path / "unused.toml")
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Reject any unexpected HTTP while validating the required CLI option."""
        requests.append(request)
        raise AssertionError("missing connection must not contact a service")

    _transport(monkeypatch, handler)
    output = tmp_path / "results"
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--task",
            str(task),
            "--output",
            str(output),
            "--json",
        ],
    )
    assert result.exit_code == 2
    assert "xeval.toml" in result.output
    assert requests == []
    assert sorted(p.name for p in output.iterdir()) == ["run.log"]
    log = (output / "run.log").read_text()
    assert "Evaluation interrupted or failed" in log
    assert "ConfigurationError" in log


def test_missing_credential_cli_message_identifies_reference_without_http(tmp_path, monkeypatch):
    task, config_path = _files(tmp_path, [])
    profile = tmp_path / "xeval.toml"
    definition = tomllib.loads(profile.read_text())
    definition["agent"]["auth"]["id_token"] = ""
    profile.write_text(toml_text(definition))
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Reject transport use when credentials fail local preflight."""
        requests.append(request)
        raise AssertionError("missing credentials must fail before HTTP")

    _transport(monkeypatch, handler)
    result = _invoke(task, config_path, tmp_path / "results")
    assert result.exit_code == 2
    assert "agent.auth.id_token" in result.output
    assert "private-token" not in result.output
    assert requests == []


def test_run_log_follows_output_overwrites_and_leaves_other_commands_untouched(
    tmp_path, monkeypatch
):
    task, config_path = _files(
        tmp_path, [{"kind": "text", "config": {"contains": "private-answer"}}]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        """Supply a business payload and a dynamic confirm for a full CLI run."""
        if request.url.path.endswith("/sessionId"):
            return httpx.Response(200, json={"returnCode": "SUC0000", "data": {"sessionId": "s"}})
        if request.method == "POST":
            return httpx.Response(200, json={"success": True})
        return httpx.Response(
            200,
            text=_sse(
                {"type": "chat", "content": "private-answer", "eventId": "1"},
                {"type": "end", "eventId": "2"},
            ),
        )

    _transport(monkeypatch, handler)
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        app, ["run", "--task", str(task), "--config", str(config_path), "--json"]
    )
    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)
    path = tmp_path / ".xeval" / "run.log"
    log = path.read_text()
    assert "Batch started" in log and "Execution finished" in log
    assert "Grader finished" in log and "Evaluation finished" in log
    assert "task=contacts" in log and "turn=1" in log
    for secret in ("private-token", "private-answer", "张三"):
        assert secret not in log
    path.write_text("old-log-marker")
    result = runner.invoke(
        app, ["run", "--task", str(task), "--config", str(config_path), "--json"]
    )
    assert result.exit_code == 0
    assert "old-log-marker" not in path.read_text()
    assert len(list((tmp_path / ".xeval").glob("*/summary.json"))) == 2
    preserved = path.read_text()
    assert runner.invoke(app, ["validate", str(task)]).exit_code == 0
    assert runner.invoke(app, ["report", "list", str(tmp_path / ".xeval")]).exit_code == 0
    assert path.read_text() == preserved
    custom = tmp_path / "custom-output"
    result = _invoke(task, config_path, custom)
    assert result.exit_code == 0
    assert (custom / "run.log").is_file()
    assert path.read_text() == preserved
    assert summary["planned"] == 1


@pytest.mark.parametrize("execution_error", [False, True])
def test_no_grade_preserves_capture_and_allows_later_regrade(
    tmp_path, monkeypatch, execution_error
):
    task, config_path = _files(tmp_path, [{"kind": "text", "config": {"contains": "answer"}}])

    def handler(request: httpx.Request) -> httpx.Response:
        """Capture an answer or a rejected submission without real network access."""
        if request.url.path.endswith("/sessionId"):
            return httpx.Response(200, json={"success": True, "data": {"sessionId": "s"}})
        if request.method == "POST":
            return httpx.Response(200, json={"success": not execution_error})
        return httpx.Response(
            200,
            text=_sse(
                {"type": "chat", "content": "answer", "eventId": "1"},
                {"type": "end", "eventId": "2"},
            ),
        )

    _transport(monkeypatch, handler)

    async def forbidden(*args, **kwargs):
        """Fail if deferred capture invokes any grader."""
        raise AssertionError("grading must be deferred")

    with monkeypatch.context() as grading_patch:
        grading_patch.setattr("xeval.evaluation.assessment.evaluate_graders", forbidden)
        result = CliRunner().invoke(
            app,
            [
                "run",
                "--task",
                str(task),
                "--config",
                str(config_path),
                "--output",
                str(tmp_path / "results"),
                "--no-grade",
                "--json",
            ],
        )
    assert result.exit_code == (1 if execution_error else 0), result.output
    summary = json.loads(result.stdout)
    trial = summary["trials"][0]
    assert trial["assessment_status"] == "skipped"
    assert trial["evaluation_status"] == "not_evaluated"
    assert trial["grades"] == []
    assert summary["passed"] == 0
    directory = Path(summary["directory"]) / trial["trial_id"]
    original = (directory / "execution.json").read_bytes()
    assert (directory / "evidence.jsonl").is_file()
    assert (directory / "assessments" / trial["assessment_id"] / "evaluation_record.json").is_file()
    if not execution_error:
        from xeval.application.queries import ReportQuery

        page = ReportQuery(tmp_path / "results").trials(Path(summary["directory"]).name)
        assert page["items"][0]["output"] == "answer"
        assert page["items"][0]["scoring"] == []
        assert page["task_reliability"][trial["task_id"]]["graded"] == 0
        later = CliRunner().invoke(
            app, ["regrade", str(directory), "--config", str(config_path), "--json"]
        )
        assert later.exit_code == 0, later.output
        graded = json.loads(later.output)["trials"][0]
        assert graded["assessment_status"] == "completed"
        assert graded["evaluation_status"] == "passed"
        assert graded["assessment_id"] != trial["assessment_id"]
        assert (directory / "execution.json").read_bytes() == original
