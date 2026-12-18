"""Exercise offline catalogs, report boundaries and the real loopback API."""

import asyncio
import json
import threading
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import yaml
from typer.testing import CliRunner

from tests.integration.test_evaluation_commands import execute, forbid
from xeval.application.queries import ReportQuery, read_summary
from xeval.application.regrading import regrade
from xeval.cli import app
from xeval.storage.artifacts import write_json
from xeval.viewer.server import ReportServer


@pytest.fixture
def captured(tmp_path: Path) -> tuple[ReportQuery, str, dict]:
    """Capture deterministic results and return their source-relative batch key."""
    summary = execute(tmp_path)
    return ReportQuery(tmp_path), Path(summary["directory"]).name, summary


@pytest.fixture
def local_server(tmp_path: Path) -> Iterator[ReportServer]:
    """Run a real loopback server and always stop its worker and socket."""
    with ReportServer(tmp_path, 0) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join(timeout=2)
            assert not worker.is_alive()


def test_task_catalog_matches_names_and_pins_templates_without_network(tmp_path, monkeypatch):
    monkeypatch.setattr("httpx.AsyncClient", forbid)
    package = tmp_path / "case"
    package.mkdir()
    value = {
        "id": "Find-Person",
        "name": "查找人员",
        "input": {"turns": [{"prompt": "李伟"}]},
        "graders": [{"id": "quality", "type": "llm", "evaluator": "GoalAccuracy"}],
    }
    (package / "task.yaml").write_text(yaml.safe_dump(value), encoding="utf-8")
    runner = CliRunner()
    for search in ("find-person", "人员"):
        result = runner.invoke(app, ["task", "list", str(tmp_path), "--search", search, "--json"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["tasks"][0]["turns"] == 1
    result = runner.invoke(app, ["task", "list", str(tmp_path), "--search", "absent", "--json"])
    assert json.loads(result.stdout) == {"tasks": []}
    result = runner.invoke(app, ["task", "show", str(tmp_path), "--id", "Find-Person", "--json"])
    assert result.exit_code == 0
    detail = json.loads(result.stdout)
    assert detail["input"]["turns"][0]["prompt"] == "李伟"
    assert detail["templates"]["quality"]["definition"]["name"] == "GoalAccuracy"
    assert runner.invoke(app, ["task", "show", str(tmp_path), "--id", "absent"]).exit_code == 2
    for command in (["validate"], ["task", "validate"]):
        result = runner.invoke(app, [*command, str(tmp_path), "--json"])
        assert result.exit_code == 0
        assert json.loads(result.stdout) == {"valid": True, "count": 1}
    duplicate = tmp_path / "duplicate"
    duplicate.mkdir()
    (duplicate / "task.yaml").write_text(yaml.safe_dump(value))
    result = runner.invoke(app, ["task", "list", str(tmp_path), "--json"])
    assert result.exit_code == 2 and not result.stdout
    assert not (tmp_path / ".xeval").exists()


def test_grader_catalog_uses_packaged_templates_and_code_schema(monkeypatch):
    monkeypatch.setattr("httpx.AsyncClient", forbid)
    runner = CliRunner()
    result = runner.invoke(app, ["grader", "list", "--json"])
    assert result.exit_code == 0
    graders = json.loads(result.stdout)["graders"]
    assert {item["name"] for item in graders} == {
        "code",
        "TaskCompletion",
        "GoalAccuracy",
        "StepEfficiency",
        "PlanQuality",
        "PlanAdherence",
        "Factuality",
        "Custom",
    }
    assert "tool_called" in json.dumps(graders[0]["schema"])
    assert next(item for item in graders if item["name"] == "Custom")["custom"] is True
    for name in ("code", "GoalAccuracy"):
        result = runner.invoke(app, ["grader", "show", name, "--json"])
        assert result.exit_code == 0
        assert json.loads(result.stdout)["name"] == name
    assert runner.invoke(app, ["grader", "show", "contract"]).exit_code == 2


def test_report_queries_are_read_only_and_regrade_refs_stay_within_source(captured, monkeypatch):
    query, key, summary = captured
    original = {path: path.read_bytes() for path in query.root.rglob("*") if path.is_file()}
    monkeypatch.setattr("httpx.AsyncClient", forbid)
    trial = summary["trials"][0]
    assert query.trials(key, search="ARCHITECTURE", limit=1)["total"] == 2
    assert query.trials(key, evaluation="failed")["total"] == 0
    detail = query.detail(key, trial["trial_id"])
    assert detail["output"] == "Observed answer"
    assert query.records(key, trial["trial_id"], "events", offset=1, limit=1)["total"] == 2
    assert query.records(key, trial["trial_id"], "evidence", reference="terminal")["offset"] == 1
    assert all(path.read_bytes() == content for path, content in original.items())
    regraded = asyncio.run(regrade(Path(summary["directory"])))
    regrade_key = Path(regraded["directory"]).relative_to(query.root).as_posix()
    assert query.detail(regrade_key, trial["trial_id"])["output"] == "Observed answer"
    rows = query.reports()["reports"]
    assert {row["operation"] for row in rows} == {"run", "regrade"}
    assert sum(row["started"] for row in rows if row["operation"] == "run") == 2
    with pytest.raises(PermissionError):
        ReportQuery(Path(regraded["directory"])).detail(".", trial["trial_id"])
    assert "report_html" not in summary and not list(query.root.rglob("*.html"))


def test_report_list_handles_corruption_and_show_ignores_failed_verdict(captured):
    query, key, summary = captured
    runner = CliRunner()
    trial = summary["trials"][0]
    trial["evaluation_status"] = "failed"
    write_json(query.root / key / "summary.json", summary)
    result = runner.invoke(app, ["report", "show", str(query.root / key), "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["trials"][0]["evaluation_status"] == "failed"
    broken = query.root / "broken"
    broken.mkdir()
    (broken / "summary.json").write_text('{"secret": invalid}')
    result = runner.invoke(app, ["report", "list", str(query.root), "--json"])
    assert result.exit_code == 1
    value = json.loads(result.stdout)
    assert len(value["reports"]) == 1 and len(value["warnings"]) == 1
    assert "secret" not in result.output
    assert runner.invoke(app, ["report", "show", str(broken)]).exit_code == 2


def test_missing_source_empty_state_and_report_commands(tmp_path, monkeypatch):
    source = tmp_path / "missing"
    assert ReportQuery(source).reports() == {"reports": [], "warnings": []}
    runner = CliRunner()
    assert runner.invoke(app, ["report", "list", str(source)]).exit_code == 2
    for args in ([str(source)], ["--output", "report.html"]):
        result = runner.invoke(app, ["report", *args])
        assert result.exit_code == 2
    seen = []

    def stop(server: ReportServer, **kwargs) -> None:
        """End the CLI loop after verifying its default browser preference."""
        seen.append(server.query.root)
        raise KeyboardInterrupt()

    monkeypatch.setattr(ReportServer, "serve_forever", stop)
    opened = []
    monkeypatch.setattr(
        "xeval.cli.reports.webbrowser.open", lambda url: opened.append(url) or False
    )
    result = runner.invoke(app, ["report", "--source", str(source), "--port", "18743"])
    assert result.exit_code == 0, result.output
    assert "Browser could not" in result.stderr and seen == [source]
    assert len(opened) == 1 and not source.exists()
    result = runner.invoke(app, ["report", "--source", str(source), "--port", "18743", "--no-open"])
    assert result.exit_code == 0 and len(opened) == 1


def test_api_assets_pagination_and_live_batch_discovery(local_server):
    server = local_server
    with httpx.Client(base_url=server.url, trust_env=False) as client:
        assert client.get("/api/reports").json()["total"] == 0
        for path in (
            "/",
            "/dashboard.js",
            "/dashboard.css",
            "/inter-latin.woff2",
            "/THIRD_PARTY_LICENSES.txt",
        ):
            response = client.get(path)
            assert response.status_code == 200 and "nosniff" in response.headers.values()
        for path in ("/app.js", "/workspace.js", "/style.css", "/details.js"):
            assert client.get(path).status_code == 404
        page = client.get("/").text
        assert 'src="/dashboard.js"' in page
        assert 'src="/details.js"' not in page
        summary = execute(server.query.root)
        response = client.get("/api/reports", params={"limit": 1})
        assert response.status_code == 200
        batch = response.json()["items"][0]["source_relative_path"]
        trials = client.get("/api/trials", params={"batch": batch, "limit": 1}).json()
        assert trials["total"] == 2 and len(trials["items"]) == 1
        trial = trials["items"][0]["trial_id"]
        detail = client.get("/api/trial", params={"batch": batch, "trial": trial}).json()
        assert detail["output"] == "Observed answer"
        records = client.get(
            "/api/records",
            params={"batch": batch, "trial": trial, "kind": "evidence", "reference": "terminal"},
        ).json()
        assert records["offset"] == 1
        assert "trials" not in client.get("/api/report", params={"batch": batch}).json()
        assert client.post("/api/report").status_code == 501
        assert client.get("/config.json").status_code == 404
        assert "report_html" not in summary


@pytest.mark.parametrize(
    "path",
    [
        "/api/reports?limit=201",
        "/api/reports?offset=-1",
        "/api/reports?limit=x",
        "/api/reports?offset=0&offset=1",
        "/api/report",
        "/api/trials?batch=x&execution=wrong",
        "/api/records?batch=x&trial=x&kind=config",
        "/api/reports?filename=config.json",
    ],
)
def test_api_rejects_invalid_queries(local_server, path):
    with httpx.Client(base_url=local_server.url, trust_env=False) as client:
        assert client.get(path).status_code == 400


def test_api_rejects_cross_origin_traversal_and_symlink_escape(local_server, tmp_path):
    server = local_server
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.mkdir()
    (outside / "summary.json").write_text('{"secret": "do not expose"}')
    (tmp_path / "escape").symlink_to(outside, target_is_directory=True)
    file_link = tmp_path / "file-link"
    file_link.mkdir()
    (file_link / "summary.json").symlink_to(outside / "summary.json")
    with httpx.Client(base_url=server.url, trust_env=False) as client:
        for batch in (str(outside), "../" + outside.name, "escape", "file-link"):
            response = client.get("/api/report", params={"batch": batch})
            assert response.status_code == 403 and "secret" not in response.text
        assert (
            client.get("/api/reports", headers={"Origin": "https://other.test"}).status_code == 403
        )
        assert client.get("/api/reports", headers={"Host": "other.test"}).status_code == 403
        assert client.get("/api/reports").json()["warnings"]
        broken = tmp_path / "broken"
        broken.mkdir()
        (broken / "summary.json").write_text('{"secret": "broken"}')
        response = client.get("/api/report", params={"batch": "broken"})
        assert response.status_code == 422 and "secret" not in response.text


def test_record_paging_preserves_corrupt_lines_and_source_files(captured):
    query, key, summary = captured
    trial = summary["trials"][0]["trial_id"]
    path = query.root / key / trial / "evidence.jsonl"
    path.write_text('\n{"id":"first"}\ninvalid\n[]\n{"id":"last"}\n')
    original = path.read_bytes()
    result = query.records(key, trial, "evidence", offset=1, limit=2)
    assert result["total"] == 4
    assert [record["line"] for record in result["items"]] == [3, 4]
    assert all(record["error"] for record in result["items"])
    assert path.read_bytes() == original
    with pytest.raises(FileNotFoundError):
        query.records(key, trial, "evidence", reference="missing")
    assert read_summary(query.root / key)["batch_id"] == summary["batch_id"]


def test_trial_file_symlink_and_assessment_identifier_are_bounded(captured, tmp_path):
    query, key, summary = captured
    trial = summary["trials"][0]
    directory = query.root / key / trial["trial_id"]
    outside = tmp_path.parent / (tmp_path.name + "-private.json")
    outside.write_text('{"secret":"outside"}')
    path = directory / "config.json"
    path.unlink()
    path.symlink_to(outside)
    with pytest.raises(PermissionError):
        query.detail(key, trial["trial_id"])
    trial["assessment_id"] = "../../other"
    write_json(query.root / key / "summary.json", summary)
    with pytest.raises(PermissionError):
        query.detail(key, trial["trial_id"])


def test_server_port_conflict_does_not_interrupt_existing_instance(local_server):
    server = local_server
    result = CliRunner().invoke(
        app,
        [
            "report",
            "--source",
            str(server.query.root),
            "--port",
            str(server.server_port),
            "--no-open",
        ],
    )
    assert result.exit_code == 2 and "--port" in result.stderr
    with httpx.Client(base_url=server.url, trust_env=False) as client:
        assert client.get("/api/reports").status_code == 200


@pytest.mark.parametrize(
    "field,value",
    [
        ("duration", "broken"),
        ("duration", float("inf")),
        ("execution", {"completed": "two"}),
        ("assessment", {"invalid": 2}),
        ("evaluation", []),
        ("token_usage", {"total_tokens": "many"}),
        ("evaluation_model_token_usage", {"total_tokens": -1}),
        ("tasks", [{"id": "broken", "input": {"turns": "broken"}, "planned_trials": 1}]),
    ],
)
def test_damaged_summary_fields_are_rejected_at_the_boundary(captured, field, value):
    query, key, summary = captured
    summary[field] = value
    # Write directly to permit testing invalid non-finite external JSON as well.
    (query.root / key / "summary.json").write_text(json.dumps(summary))
    result = CliRunner().invoke(app, ["report", "show", str(query.root / key), "--json"])
    assert result.exit_code == 2 and not result.stdout
    result = query.reports()
    assert result["reports"] == [] and len(result["warnings"]) == 1


@pytest.mark.parametrize(
    "artifact,field,value",
    [
        ("config.json", "task", {"id": "architecture", "input": {"turns": "broken"}}),
        ("config.json", "task", {"id": "different", "input": {"turns": [{"prompt": "q"}]}}),
        ("evaluation_record.json", "output", ["broken"]),
        ("scoring-config.json", "graders", ["broken"]),
        ("scoring-config.json", "graders", [{"id": "quality", "type": "llm", "evaluator": "bad"}]),
        ("scoring-config.json", "graders", [{"id": "code", "type": "code", "assertions": []}]),
    ],
)
def test_damaged_trial_details_return_structured_api_errors(local_server, artifact, field, value):
    from xeval.storage.artifacts import read_json_object

    server = local_server
    summary = execute(server.query.root)
    trial = summary["trials"][0]
    batch = Path(summary["directory"])
    directory = batch / trial["trial_id"]
    if artifact == "config.json":
        path = directory / artifact
    else:
        path = (
            directory
            / "assessments"
            / trial["assessment_id"]
            / ("config.json" if artifact == "scoring-config.json" else artifact)
        )
    content = read_json_object(path)
    content[field] = value
    write_json(path, content)
    with httpx.Client(base_url=server.url, trust_env=False) as client:
        result = client.get("/api/trial", params={"batch": batch.name, "trial": trial["trial_id"]})
        assert result.status_code == 422
        assert result.json()["error"]["code"] == "invalid_artifact"
        assert "broken" not in result.text


@pytest.mark.parametrize("single,external", [(False, False), (True, False), (False, True)])
def test_regrade_viewer_hint_contains_original_trial_and_report(captured, capsys, single, external):
    from xeval.application.queries import report_source
    from xeval.cli.presentation import print_summary

    query, _, summary = captured
    source = Path(summary["directory"])
    if single:
        source = source / summary["trials"][0]["trial_id"]
    output = query.root / "separate-output" if external else None
    revised = asyncio.run(regrade(source, output=output))
    root = report_source(revised)
    report = Path(revised["directory"])
    key = report.relative_to(root).as_posix()
    view = ReportQuery(root)
    trial_id = revised["trials"][0]["trial_id"]
    assert view.detail(key, trial_id)["output"] == "Observed answer"
    assert view.records(key, trial_id, "evidence")["total"] == 2
    print_summary(revised)
    # Rich may wrap the command on narrow terminals; preserve its exact content.
    assert str(root).replace("\n", "") in capsys.readouterr().out.replace("\n", "")


def test_http_and_application_share_status_validation(local_server):
    from typing import get_args

    from xeval.domain.results import EvaluationStatus, ExecutionStatus

    server = local_server
    summary = execute(server.query.root)
    key = Path(summary["directory"]).name
    with httpx.Client(base_url=server.url, trust_env=False) as client:
        for field, status_type in (
            ("execution", ExecutionStatus),
            ("evaluation", EvaluationStatus),
        ):
            for status in get_args(status_type):
                expected = server.query.trials(key, **{field: status})
                result = client.get("/api/trials", params={"batch": key, field: status})
                assert result.status_code == 200
                assert result.json() == expected
            with pytest.raises(ValueError):
                server.query.trials(key, **{field: "invalid"})
            assert (
                client.get("/api/trials", params={"batch": key, field: "invalid"}).status_code
                == 400
            )


@pytest.mark.parametrize("examples", ["examples/demo", "examples/tool-call-validation"])
def test_real_conditional_cases_round_trip_through_execution_and_report_api(local_server, examples):
    from tests.integration.test_architecture import CanonicalAgent, connection
    from xeval.application.service import run_evaluation
    from xeval.config.loading import load_tasks
    from xeval.domain.events import TokenUsage
    from xeval.domain.tasks import BatchOptions
    from xeval.evaluation.model_client import ModelAssessment, ModelEvaluationVerdict

    class Model:
        """Score public observations locally, without an HTTP client or credentials."""

        def snapshot(self) -> dict:
            """Identify the deterministic scoring fixture."""
            return {"model": "fixture"}

        async def assess(self, request) -> ModelAssessment:
            """Return a known score after exercising the normal template rendering."""
            return ModelAssessment(
                ModelEvaluationVerdict(status="scored", score=1.0, reason="Fixture score"),
                "{}",
                TokenUsage(),
                "fixture",
                0,
            )

    server = local_server
    selected = load_tasks(Path(examples))
    model = Model()
    summary = asyncio.run(
        run_evaluation(
            selected,
            BatchOptions(),
            connection(),
            server.query.root,
            lambda _: CanonicalAgent(),
            evaluation_model=model,
        )
    )
    batch = Path(summary["directory"]).name
    with httpx.Client(base_url=server.url, trust_env=False) as client:
        for trial in summary["trials"]:
            assert trial["execution_status"] == "completed"
            response = client.get("/api/trial", params={"batch": batch, "trial": trial["trial_id"]})
            assert response.status_code == 200, response.text
            assert response.json()["graders"]
    revised = asyncio.run(regrade(Path(summary["directory"]), evaluation_model=model))
    key = Path(revised["directory"]).relative_to(server.query.root).as_posix()
    assert all(
        server.query.detail(key, trial["trial_id"])["graders"] for trial in revised["trials"]
    )
