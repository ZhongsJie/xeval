"""Exercise evaluation commands over saved evidence without external services."""

import asyncio
import json
from pathlib import Path

import pytest
import yaml
from rich.progress import Progress
from typer.testing import CliRunner

from tests.integration.test_architecture import CanonicalAgent, connection, task
from tests.unit.evaluation.test_experiments import identity
from xeval.application.queries import ReportQuery
from xeval.application.service import run_evaluation
from xeval.cli import app
from xeval.domain.tasks import BatchOptions
from xeval.storage.artifacts import read_json_object


@pytest.fixture
def scoring_directory(tmp_path, monkeypatch):
    """Provide an isolated default configuration with no model or Agent."""
    (tmp_path / "xeval.toml").write_text("")
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def regrade_progress(monkeypatch):
    """Record real Rich progress updates and verify its display is closed."""
    instances = []
    updates = []

    class RecordingProgress(Progress):
        """Keep real progress behavior while recording public update calls."""

        def __init__(self, *args, **kwargs):
            """Capture this progress instance for lifecycle assertions."""
            super().__init__(*args, **kwargs)
            instances.append(self)

        def update(self, task_id, **kwargs):
            """Record the visible count and label before updating Rich."""
            updates.append(kwargs)
            return super().update(task_id, **kwargs)

    monkeypatch.setattr("xeval.cli.evaluation.Progress", RecordingProgress)
    yield updates
    assert instances and all(not progress.live.is_started for progress in instances)


def execute(root: Path) -> dict:
    """Capture and grade two independent trials through the application interface."""
    return asyncio.run(
        run_evaluation(
            [task()],
            BatchOptions(repeat=2),
            connection(),
            root,
            lambda _: CanonicalAgent(),
            experiment=identity(),
        )
    )


def forbid(*args, **kwargs):
    """Reject unexpected network-client acquisition during local command execution."""
    raise AssertionError("No network client may be created")


@pytest.mark.parametrize("single", [False, True])
def test_code_regrade_creates_independent_report_without_mutating_source(
    tmp_path, monkeypatch, single, scoring_directory, regrade_progress
):
    summary = execute(tmp_path)
    batch = Path(summary["directory"])
    trial = batch / summary["trials"][0]["trial_id"]
    source = trial if single else batch
    original = {path: path.read_bytes() for path in batch.rglob("*.json*")}
    monkeypatch.setattr("httpx.AsyncClient", forbid)
    monkeypatch.setattr("xeval.adapters.factory.create_adapter", forbid)
    result = CliRunner().invoke(app, ["regrade", str(source), "--json"])
    assert result.exit_code == 0, result.output
    regraded = json.loads(result.stdout)
    assert regraded["operation"] == "regrade"
    assert len(regraded["trials"]) == (1 if single else 2)
    assert all(path.read_bytes() == content for path, content in original.items())
    assert "report_html" not in regraded
    assert not list(Path(regraded["directory"]).glob("*.html"))
    query = ReportQuery(tmp_path)
    key = Path(regraded["directory"]).relative_to(tmp_path).as_posix()
    assert query.detail(key, regraded["trials"][0]["trial_id"])["output"] == "Observed answer"
    assert all(
        t["assessment_id"] not in {t["assessment_id"] for t in summary["trials"]}
        for t in regraded["trials"]
    )
    assert all(t["artifact_path"].startswith("..") for t in regraded["trials"])
    count = 1 if single else 2
    assert [update["completed"] for update in regrade_progress] == [
        value for index in range(count) for value in (index, index + 1)
    ]
    assert all(update["total"] == count for update in regrade_progress)
    assert f"Trial {count}/{count}" in regrade_progress[-1]["description"]


def test_regrade_replaces_only_graders_and_preserves_new_rubric_in_report(
    tmp_path, scoring_directory
):
    summary = execute(tmp_path)
    replacement = task()
    replacement.graders[0].assertions[0].config.contains = "Missing content"
    manifest = tmp_path / "replacement.yaml"
    manifest.write_text(yaml.safe_dump(replacement.model_dump(mode="json")))
    result = CliRunner().invoke(
        app, ["regrade", summary["directory"], "--tasks", str(manifest), "--json"]
    )
    assert result.exit_code == 1, result.output
    regraded = json.loads(result.stdout)
    assert regraded["passed"] == 0
    key = Path(regraded["directory"]).relative_to(tmp_path).as_posix()
    detail = ReportQuery(tmp_path).detail(key, regraded["trials"][0]["trial_id"])
    assert detail["graders"][0]["assertions"][0]["config"]["contains"] == "Missing content"
    assert read_json_object(Path(summary["directory"]) / "summary.json")["passed"] == 2
    replacement.input.turns[0].prompt = "Different input"
    manifest.write_text(yaml.safe_dump(replacement.model_dump(mode="json")))
    result = CliRunner().invoke(app, ["regrade", summary["directory"], "--tasks", str(manifest)])
    assert result.exit_code == 2 and "graders only" in result.output


def test_compare_command_lists_changed_and_unknown_conditions(tmp_path):
    summary = execute(tmp_path)
    candidate = tmp_path / "candidate.json"
    changed = json.loads(json.dumps(summary))
    changed["experiment"]["identity"]["target_version"] = "agent-v2"
    candidate.write_text(json.dumps(changed))
    runner = CliRunner()
    result = runner.invoke(app, ["compare", summary["directory"], str(candidate), "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["differences"] == ["target_version"]
    result = runner.invoke(
        app,
        ["compare", summary["directory"], str(candidate), "--variable", "target_version", "--json"],
    )
    assert result.exit_code == 0 and json.loads(result.stdout)["status"] == "comparable"
    changed["experiment"]["identity"]["environment_version"] = None
    candidate.write_text(json.dumps(changed))
    result = runner.invoke(
        app,
        ["compare", summary["directory"], str(candidate), "--variable", "target_version", "--json"],
    )
    assert result.exit_code == 1 and json.loads(result.stdout)["status"] == "unknown"


@pytest.mark.parametrize("explicit_config", [False, True])
def test_model_only_config_and_cancellation_do_not_require_agent_credentials(
    tmp_path, monkeypatch, explicit_config, regrade_progress
):
    import httpx

    summary = execute(tmp_path)
    replacement = task()
    definition = replacement.model_dump(mode="json")
    definition["graders"] = [
        {"id": "quality", "type": "llm", "evaluator": "Custom", "rubric": "Check relevance."}
    ]
    manifest = tmp_path / "model-task.yaml"
    manifest.write_text(yaml.safe_dump(definition))
    monkeypatch.chdir(tmp_path)
    config = tmp_path / ("scoring.toml" if explicit_config else "xeval.toml")
    config.write_text('[evaluation_model]\nbase_url = "http://model.test/v1"\nmodel = "fixture"\n')
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Permit only scoring requests, then simulate user cancellation."""
        requests.append(request)
        assert request.url.host == "model.test"
        assert "id-token" not in request.headers
        raise asyncio.CancelledError()

    original = httpx.AsyncClient
    monkeypatch.setattr(
        "xeval.evaluation.model_client.httpx.AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )
    result = CliRunner().invoke(
        app,
        [
            "regrade",
            summary["directory"],
            "--tasks",
            str(manifest),
            *(["--config", str(config)] if explicit_config else []),
            "--json",
        ],
    )
    assert result.exit_code == 130, result.output
    regraded = json.loads(result.stdout)
    assert len(requests) == len(regraded["trials"]) == 1
    assert regraded["planned"] == 2
    assert regraded["trials"][0]["execution_status"] == "completed"
    assert regraded["trials"][0]["assessment_status"] == "cancelled"
    assert [update["completed"] for update in regrade_progress] == [0, 1]
    assert all(update["total"] == 2 for update in regrade_progress)

    assert read_json_object(Path(summary["directory"]) / "summary.json")["passed"] == 2


@pytest.mark.parametrize(
    "folder,tool,arguments",
    [
        ("find-person", "directory-search", {"type": "user", "keyword": "林示例"}),
        ("find-groups", "group-search", {"member_names": ["林示例"]}),
    ],
)
@pytest.mark.parametrize(
    "behavior,expected",
    [
        ("correct", "passed"),
        ("wrong_arguments", "failed"),
        ("missing_result", "indeterminate"),
        ("unknown_status", "indeterminate"),
    ],
)
async def test_tool_validation_examples_link_protocol_result_evidence(
    tmp_path, folder, tool, arguments, behavior, expected
):
    import httpx

    from xeval.adapters.xagent import XAgentAdapter
    from xeval.config.loading import load_tasks

    actual = arguments if behavior != "wrong_arguments" else {"unrelated": "value"}
    events = [
        {
            "type": "toolUsed",
            "tool": tool,
            "toolUseId": "call-1",
            "input": actual,
            "eventId": "call",
        }
    ]
    if behavior != "missing_result":
        response = {
            "type": "toolResult",
            "toolName": tool,
            "toolUseId": "call-1",
            "output": "failed",
            "eventId": "result",
        }
        if behavior != "unknown_status":
            response["error"] = False
        events.append(response)
    events.append({"type": "end", "eventId": "end"})

    def handler(request: httpx.Request) -> httpx.Response:
        """Expose only the explicit protocol facts needed for the selected case."""
        if request.url.path.endswith("sessionId"):
            return httpx.Response(200, json={"success": True, "data": {"sessionId": "s"}})
        if request.method == "POST":
            return httpx.Response(200, json={"success": True})
        return httpx.Response(
            200, text="".join("data: " + json.dumps(event) + "\n\n" for event in events)
        )

    config = connection()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        summary = await run_evaluation(
            load_tasks(Path("examples/tool-call-validation") / folder),
            BatchOptions(),
            config,
            tmp_path,
            lambda _: XAgentAdapter(config, client),
        )
    trial = summary["trials"][0]
    assert trial["evaluation_status"] == expected
    assertion = trial["grades"][0]["assertions"][0]
    assert assertion["evidence_ids"]
    if behavior == "correct":
        assert len(assertion["evidence_ids"]) == 2
        assert assertion["status"] == "passed"


def test_report_catalog_distinguishes_regrading_from_agent_executions(tmp_path, scoring_directory):
    summary = execute(tmp_path)
    result = CliRunner().invoke(app, ["regrade", summary["directory"], "--json"])
    assert result.exit_code == 0, result.output
    reports = ReportQuery(tmp_path).reports()["reports"]
    assert len(reports) == 2
    assert sorted(report["operation"] for report in reports) == ["regrade", "run"]
    assert sum(report["started"] for report in reports if report["operation"] == "run") == 2


def test_regrade_does_not_return_success_for_failed_execution_without_graders(
    tmp_path, scoring_directory
):
    from xeval.adapters.base import SubmissionError
    from xeval.execution.lifecycle import capture_trial

    class BrokenAgent(CanonicalAgent):
        """Fail submission before producing any observable behavior."""

        async def submit(self, context, prompt):
            """Report explicit rejection without retrying input."""
            raise SubmissionError("Rejected", "rejected")

    selected = task()
    selected.graders = []
    execution = asyncio.run(capture_trial(selected, 1, BrokenAgent(), connection(), tmp_path))
    result = CliRunner().invoke(app, ["regrade", str(tmp_path / execution.trial_id), "--json"])
    assert result.exit_code == 1, result.output
    summary = json.loads(result.stdout)
    assert summary["trials"][0]["execution_status"] == "error"
    assert summary["passed"] == 0


@pytest.mark.parametrize("damage", ["wrong-path", "wrong-id", "wrong-fingerprint", "duplicate"])
def test_regrade_rejects_mismatched_sources_before_writing_assessments(
    tmp_path, damage, scoring_directory
):
    from xeval.storage.artifacts import write_json

    original = execute(tmp_path)
    other = execute(tmp_path)
    damaged = json.loads(json.dumps(original))
    if damage == "wrong-path":
        damaged["trials"][0]["artifact_path"] = str(
            Path(other["directory"]) / other["trials"][0]["trial_id"]
        )
    elif damage == "wrong-id":
        damaged["trials"][0]["trial_id"] = "incorrect-id"
        damaged["trials"][0]["artifact_path"] = str(
            Path(original["directory"]) / original["trials"][0]["trial_id"]
        )
    elif damage == "wrong-fingerprint":
        damaged["trials"][0]["task_fingerprint"] = "incorrect-fingerprint"
    else:
        damaged["trials"].append(json.loads(json.dumps(damaged["trials"][0])))
    # Put the corrupted entry last: validation must finish for every source
    # before even the first valid source receives a new assessment.
    damaged["trials"].reverse()
    write_json(Path(original["directory"]) / "summary.json", damaged)
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    output = tmp_path / "must-not-be-created"
    result = CliRunner().invoke(
        app, ["regrade", original["directory"], "--output", str(output), "--json"]
    )
    assert result.exit_code == 2 and not result.stdout
    assert "match" in result.stderr or "duplicate" in result.stderr
    assert not output.exists()
    assert set(before) == {path for path in tmp_path.rglob("*") if path.is_file()}
    assert all(path.read_bytes() == value for path, value in before.items())


@pytest.mark.parametrize("payload", ["{}", "[]", '{"experiment": null}', "{broken"])
@pytest.mark.parametrize("command", ["compare", "regrade"])
def test_invalid_summary_commands_return_read_error_without_traceback(
    tmp_path, payload, command, scoring_directory
):
    source = tmp_path / "summary.json"
    source.write_text(payload)
    args = [command, str(source)]
    if command == "compare":
        args.append(str(source))
    result = CliRunner().invoke(app, [*args, "--json"])
    assert result.exit_code == 2 and not result.stdout
    assert "Invalid batch summary" in result.stderr
    assert "Traceback" not in result.output
    assert not (tmp_path / "regrades").exists()


def test_saved_unversioned_experiments_remain_unknown_to_cli_comparison(tmp_path):
    summary = execute(tmp_path)
    candidate = json.loads(json.dumps(summary))
    del candidate["experiment"]["fingerprint_version"]
    path = tmp_path / "unversioned-summary.json"
    path.write_text(json.dumps(candidate))
    result = CliRunner().invoke(app, ["compare", summary["directory"], str(path), "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["status"] == "unknown"
    assert json.loads(result.stdout)["unknown"] == ["fingerprint_version"]


async def test_explicit_null_changes_actual_grade_and_execution_identity(tmp_path):
    from xeval.domain.tasks import Task

    results = []
    for condition in ({"exists": True}, {"exists": True, "equals": None}):
        selected = Task.model_validate(
            {
                "id": "conditional",
                "input": {"turns": [{"prompt": "Question"}]},
                "graders": [
                    {
                        "id": "answer",
                        "type": "code",
                        "assertions": [
                            {
                                "kind": "event",
                                "config": {
                                    "where": {"kind": {"equals": "message"}},
                                    "require": {"output": condition},
                                },
                            }
                        ],
                    }
                ],
            }
        )
        summary = await run_evaluation(
            [selected], BatchOptions(), connection(), tmp_path, lambda _: CanonicalAgent()
        )
        results.append(summary["trials"][0])
    assert [trial["evaluation_status"] for trial in results] == ["passed", "failed"]
    assert results[0]["task_fingerprint"] != results[1]["task_fingerprint"]
    assert results[0]["grader_fingerprint"] != results[1]["grader_fingerprint"]


@pytest.mark.parametrize("contents", [None, "invalid = ["])
def test_regrade_rejects_missing_or_invalid_default_config(tmp_path, monkeypatch, contents):
    summary = execute(tmp_path)
    monkeypatch.chdir(tmp_path)
    if contents is not None:
        (tmp_path / "xeval.toml").write_text(contents)
    before = set(tmp_path.rglob("assessment.json"))
    result = CliRunner().invoke(app, ["regrade", summary["directory"], "--json"])
    assert result.exit_code == 2
    assert "xeval.toml" in result.stderr
    assert not result.stdout
    assert set(tmp_path.rglob("assessment.json")) == before
    assert not (Path(summary["directory"]) / "regrades").exists()
