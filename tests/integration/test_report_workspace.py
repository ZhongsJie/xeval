"""Verify the compact workspace through saved artifacts and loopback reads."""

from copy import deepcopy
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import httpx
import pytest

from tests.integration.test_catalog_viewer import local_server as _existing_local_server
from tests.regression_helpers import saved_batch
from xeval.application.queries import ReportQuery
from xeval.application.report_models import ReportFilters
from xeval.storage.artifacts import read_json_object, write_json


@pytest.fixture
def local_server(tmp_path):
    """Reuse the existing loopback server lifecycle and cleanup contract."""
    yield from _existing_local_server.__wrapped__(tmp_path)


@pytest.fixture
async def workspace(tmp_path):
    """Save three observed Trials and independent usage coverage observations."""
    summary = await saved_batch(tmp_path, [True, False, True])
    for trial, input_tokens, output_tokens in zip(
        summary["trials"], [100, 0, None], [10, None, 20], strict=True
    ):
        trial["token_usage"]["input_tokens"] = input_tokens
        trial["token_usage"]["output_tokens"] = output_tokens
    write_json(Path(summary["directory"]) / "summary.json", summary)
    return ReportQuery(tmp_path), Path(summary["directory"]).name, summary


def test_task_coverage_precedes_filters_and_grader_projection(workspace):
    query, batch, summary = workspace
    grader = summary["trials"][0]["grades"][0]["grader_id"]
    result = query.tasks(batch, ReportFilters(evaluation="failed", grader_columns=[grader]), k=2)
    task = result["items"][0]
    assert task["started"] == 3 and task["matching_trials"] == 1
    assert task["unstable"]
    assert task["performance"]["input_tokens"] == {"value": 50.0, "known": 2, "total": 3}
    assert task["performance"]["output_tokens"] == {"value": 15.0, "known": 2, "total": 3}
    assert task["reliability"]["pass_at_k"] == 1
    assert task["reliability"]["pass_pow_k"] == pytest.approx(1 / 3)
    assert task["grader_cells"][0]["counts"]["failed"] == 1
    assert task["grader_cells"][0]["score"]["known"] == 3
    assert query.tasks(batch, ReportFilters(unstable=False))["total"] == 0


def test_compact_reads_open_only_summary_and_preserve_artifacts(workspace, monkeypatch):
    query, batch, summary = workspace
    original = {path: path.read_bytes() for path in query.root.rglob("*") if path.is_file()}
    reads = []

    def tracked(path):
        """Observe the public artifact-read boundary without replacing validation."""
        reads.append(path.name)
        return read_json_object(path)

    monkeypatch.setattr("xeval.application.queries.read_json_object", tracked)
    query.tasks(batch)
    row = query.compact_trials(batch, limit=1)["items"][0]
    query.analysis(batch, "scoring")
    assert set(reads) == {"summary.json"}
    assert not {"input", "output", "turns", "grades", "artifact_path"} & row.keys()
    assert all(path.read_bytes() == value for path, value in original.items())
    assert query.compact_summary(batch)["task_count"] == 1
    assert "directory" not in query.compact_summary(batch)


def test_global_task_sort_paging_and_unstarted_membership(workspace):
    query, batch, summary = workspace
    template = summary["trials"][0]
    plan = summary["tasks"][0]
    summary["tasks"] = []
    summary["trials"] = []
    for index in range(100):
        identifier = f"task-{index:03}"
        declared = deepcopy(plan)
        declared.update(id=identifier, planned_trials=5)
        summary["tasks"].append(declared)
        for iteration in range(5):
            trial = deepcopy(template)
            trial.update(
                task_id=identifier,
                trial_id=f"trial-{index}-{iteration}",
                iteration=iteration + 1,
                duration=float(index),
            )
            summary["trials"].append(trial)
    unstarted = deepcopy(plan)
    unstarted.update(id="unstarted", planned_trials=5)
    summary["tasks"].append(unstarted)
    write_json(query.root / batch / "summary.json", summary)
    result = query.tasks(batch, ReportFilters(sort="duration"), limit=10)
    assert result["total"] == 101 and result["matched_trials"] == 500
    assert [item["task_id"] for item in result["items"]] == [
        f"task-{index:03}" for index in range(99, 89, -1)
    ]
    final = query.tasks(batch, ReportFilters(sort="duration"), offset=100, limit=10)
    assert final["items"][0]["task_id"] == "unstarted"
    assert final["items"][0]["performance"]["input_tokens"]["value"] is None
    located = query.tasks(batch, limit=20, locate_trial="trial-77-0")
    assert located["offset"] == 60 and located["located_task_id"] == "task-077"


def test_same_trial_conditions_and_missing_grader_are_explicit(workspace):
    query, batch, summary = workspace
    identifier = "quality:custom / odd"
    first, second, third = summary["trials"]
    first["grades"][0]["grader_id"] = identifier
    second["grades"][0]["grader_id"] = identifier
    first["execution_status"] = "error"
    third["grades"] = []
    write_json(query.root / batch / "summary.json", summary)
    assert query.tasks(batch, ReportFilters(execution="error", evaluation="failed"))["total"] == 0
    result = query.analysis(batch, "scoring")["items"][0]
    assert result["grader_id"] == identifier
    assert result["counts"]["not_present"] == 1
    assert sum(result["counts"].values()) == 3
    missing = query.compact_trials(
        batch, ReportFilters(grader_id=identifier, grader_status="not_present")
    )
    assert missing["total"] == 1 and missing["items"][0]["trial_id"] == third["trial_id"]
    zero = query.compact_trials(batch, ReportFilters(grader_id=identifier, score_max=0))
    assert zero["total"] == 1 and zero["items"][0]["trial_id"] == second["trial_id"]


def test_navigation_uses_full_matching_set_and_scoped_page_sizes(workspace):
    query, batch, summary = workspace
    ids = [trial["trial_id"] for trial in summary["trials"]]
    nav = query.navigation(batch, ids[1], child_limit=1)
    assert nav["previous_trial_id"] == ids[0] and nav["next_trial_id"] == ids[2]
    assert nav["next_location"]["child_offset"] == 2
    outside = query.navigation(batch, ids[0], ReportFilters(evaluation="failed"))
    assert not outside["selected_in_scope"] and outside["position"] is None
    assert outside["previous_trial_id"] is None


def test_content_keeps_output_when_scoring_or_input_config_is_damaged(workspace):
    query, batch, summary = workspace
    trial = summary["trials"][0]
    directory = query.root / batch / trial["trial_id"]
    (directory / "config.json").write_text("invalid")
    (directory / "assessments" / trial["assessment_id"] / "config.json").write_text("invalid")
    content = query.content(batch, trial["trial_id"])
    assert content["input_error"] and content["configured_turns"] is None
    assert content["output"] == "Observed answer" and content["output_state"] == "available"
    assert len(content["grades"]) == len(trial["grades"])
    output = directory / "assessments" / trial["assessment_id"] / "evaluation_record.json"
    value = read_json_object(output)
    value["output"] = ""
    write_json(output, value)
    assert query.content(batch, trial["trial_id"])["output_state"] == "empty"
    output.unlink()
    assert query.content(batch, trial["trial_id"])["output_state"] == "unavailable"


def test_record_filter_reference_and_corruption_keep_source_positions(workspace):
    query, batch, summary = workspace
    trial = summary["trials"][0]["trial_id"]
    path = query.root / batch / trial / "events.jsonl"
    path.write_text(
        '\n{"kind":"message","turn_index":1,"evidence_id":"a"}\ninvalid\n{"kind":"tool_call","turn_index":2,"evidence_id":"b"}\n{"kind":"tool_result","turn_index":2,"evidence_id":"b"}\n'
    )
    page = query.records(batch, trial, "events", evidence_id="b", limit=2)
    assert page["total"] == 3 and page["diagnostic_count"] == 1
    assert [item["line"] for item in page["items"]] == [3, 4]
    reference = query.records(batch, trial, "events", reference="b", limit=2)
    assert reference["offset"] == 2 and reference["selected_line"] == 4
    assert query.records(batch, trial, "events", evidence_id="missing")["diagnostic_count"] == 1


@pytest.mark.parametrize(
    "params",
    [
        {"grader_columns": '["a","a"]'},
        {"grader_columns": '"a"'},
        {"grader_columns": "[1]"},
        {"grader_columns": '[""]'},
        {"grader_columns": "[" + ",".join(f'"g{i}"' for i in range(21)) + "]"},
        {"score_min": "nan", "grader_id": "quality"},
        {"score_min": "0.2"},
        {"sort": "score"},
        {"unstable": "yes"},
        {"k": "2147483648"},
        {"include_previews": "yes"},
    ],
)
def test_http_rejects_invalid_workspace_controls_before_artifact_reads(local_server, params):
    with httpx.Client(base_url=local_server.url, trust_env=False) as client:
        response = client.get("/api/tasks", params={"batch": "not-read", **params})
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_request"


async def test_http_workspace_and_legacy_projections_share_boundaries(local_server):
    summary = await saved_batch(local_server.query.root, [True, False])
    batch = Path(summary["directory"]).name
    with httpx.Client(base_url=local_server.url, trust_env=False) as client:
        result = client.get("/api/tasks", params={"batch": batch, "limit": 1})
        assert result.status_code == 200, result.text
        assert result.json()["items"][0]["started"] == 2
        compact = client.get("/api/trials", params={"batch": batch, "projection": "compact"}).json()
        assert "output" not in compact["items"][0]
        legacy = client.get("/api/trials", params={"batch": batch}).json()
        assert "output" in legacy["items"][0]
        assert (
            client.get(
                "/api/tasks", params={"batch": batch}, headers={"Origin": "https://other.test"}
            ).status_code
            == 403
        )
        assert client.get("/api/tasks", params={"batch": "../outside"}).status_code == 403
        assert (
            client.get("/api/trials", params={"batch": batch, "sort": "duration"}).status_code
            == 400
        )
        overview = client.get(
            "/api/analysis", params={"batch": batch, "section": "overview"}
        ).json()
        assert overview["scope"] == "full_batch" and overview["top_failed_tasks"][0]["failed"] == 1
        trial = compact["items"][0]["trial_id"]
        assert (
            client.get(
                "/api/records",
                params={
                    "batch": batch,
                    "trial": trial,
                    "kind": "events",
                    "reference": "x",
                    "event_kind": "message",
                },
            ).status_code
            == 400
        )


def test_cancelled_grader_error_and_identity_conflict_are_not_passing(workspace):
    query, batch, summary = workspace
    first, second, third = summary["trials"]
    identifier = first["grades"][0]["grader_id"]
    first["grades"][0].update(status="indeterminate", issue="cancelled", error="Cancelled")
    second["grades"][0].update(status="indeterminate", issue="grader_error", error="Failed")
    third["task_fingerprint"] = "different-task-fingerprint"
    write_json(query.root / batch / "summary.json", summary)
    row = query.tasks(batch, ReportFilters(grader_columns=[identifier]))["items"][0]
    assert row["identity_warning"]
    assert row["grader_cells"][0]["score"]["value"] is None
    assert row["grader_cells"][0]["counts"]["cancelled"] == 1
    assert row["grader_cells"][0]["counts"]["error"] == 1
    assert query.compact_trials(batch, ReportFilters(assessment_error=True))["total"] == 1


def test_duplicate_saved_ids_fail_without_manufacturing_statistics(workspace):
    query, batch, summary = workspace
    summary["trials"].append(deepcopy(summary["trials"][0]))
    write_json(query.root / batch / "summary.json", summary)
    with pytest.raises(ValueError, match="Duplicate Trial"):
        query.tasks(batch)


def test_token_sort_keeps_missing_last_in_both_directions(workspace):
    query, batch, summary = workspace
    ids = [trial["trial_id"] for trial in summary["trials"]]
    for direction, expected in (("asc", [ids[1], ids[0], ids[2]]), ("desc", ids)):
        rows = query.compact_trials(batch, ReportFilters(sort="input_tokens", direction=direction))[
            "items"
        ]
        assert [row["trial_id"] for row in rows] == expected


async def test_compact_summary_reconciles_only_requested_grader_preferences(local_server):
    summary = await saved_batch(local_server.query.root, [True, False])
    batch = Path(summary["directory"]).name
    grader = summary["trials"][0]["grades"][0]["grader_id"]
    with httpx.Client(base_url=local_server.url, trust_env=False) as client:
        response = client.get(
            "/api/report",
            params={
                "batch": batch,
                "projection": "compact",
                "grader_columns": f'["{grader}","unavailable"]',
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["available_grader_ids"] == [grader]
        assert (
            client.get(
                "/api/report",
                params={
                    "batch": batch,
                    "projection": "compact",
                    "grader_columns": '["same","same"]',
                },
            ).status_code
            == 400
        )


def test_selected_content_preserves_turn_and_termination_metadata(workspace):
    query, batch, summary = workspace
    trial = summary["trials"][0]
    content = query.content(batch, trial["trial_id"])
    assert content["result"]["termination_reason"] == trial["termination_reason"]
    assert content["result"]["turns"] == trial["turns"]
    assert content["result"]["planned_turns"] == trial["planned_turns"]
    assert content["result"]["capture_complete"] == trial["capture_complete"]
    assert "tags" in content["task"]
    compact = query.compact_trials(batch)["items"][0]
    assert "turns" not in compact


def test_opt_in_task_preview_uses_matching_trial_without_changing_full_metrics(
    workspace, monkeypatch
):
    query, batch, summary = workspace
    reads = []

    def tracked(path):
        """Count selected output reads at the existing artifact boundary."""
        reads.append(path)
        return read_json_object(path)

    monkeypatch.setattr("xeval.application.queries.read_json_object", tracked)
    row = query.tasks(batch, ReportFilters(evaluation="failed"), include_previews=True)["items"][0]
    assert row["started"] == 3 and row["matching_trials"] == 1
    assert row["preview"]["trial_id"] == summary["trials"][1]["trial_id"]
    assert row["preview"]["output"] == "Different answer"
    assert row["preview"]["output_state"] == "available"
    assert [path.name for path in reads].count("evaluation_record.json") == 1
    assert all(path.name not in {"events.jsonl", "evidence.jsonl", "config.json"} for path in reads)
    assert "preview" not in query.tasks(batch)["items"][0]


def test_row_preview_bounds_text_and_isolates_empty_or_unavailable_output(workspace):
    query, batch, summary = workspace
    trial = summary["trials"][0]
    path = query.root / batch / trial["trial_id"] / "assessments" / trial["assessment_id"]
    record = read_json_object(path / "evaluation_record.json")
    record["output"] = "x" * 1200
    write_json(path / "evaluation_record.json", record)
    preview = query.compact_trials(batch, limit=1, include_previews=True)["items"][0]["preview"]
    assert preview["output"] == "x" * 800 and preview["output_truncated"]
    assert "scoring" not in preview
    record["output"] = ""
    write_json(path / "evaluation_record.json", record)
    assert (
        query.tasks(batch, include_previews=True)["items"][0]["preview"]["output_state"] == "empty"
    )
    (path / "evaluation_record.json").unlink()
    rows = query.compact_trials(batch, include_previews=True)["items"]
    assert rows[0]["preview"]["output_state"] == "unavailable"
    assert rows[0]["preview"]["output_error"]
    assert rows[1]["preview"]["output_state"] == "available"


def test_unstarted_task_preview_preserves_configured_input_without_fake_trial(workspace):
    query, batch, summary = workspace
    summary["trials"] = []
    summary["tasks"][0]["input"]["turns"][0]["prompt"] = "x" * 1200
    write_json(query.root / batch / "summary.json", summary)
    preview = query.tasks(batch, include_previews=True)["items"][0]["preview"]
    assert preview["input"] and preview["trial_id"] is None
    assert preview["input_truncated"]
    assert preview["output"] is None and preview["output_state"] == "not_started"
    full = query.task_input(batch, summary["tasks"][0]["id"])
    assert full["task"]["input"]["turns"][0]["prompt"] == "x" * 1200
    assert "trials" not in full and "directory" not in full


async def test_http_preview_projection_is_opt_in_and_legacy_trials_reject_it(local_server):
    summary = await saved_batch(local_server.query.root, [True, False])
    batch = Path(summary["directory"]).name
    with httpx.Client(base_url=local_server.url, trust_env=False) as client:
        response = client.get("/api/tasks", params={"batch": batch, "include_previews": "true"})
        assert response.status_code == 200
        assert (
            response.json()["items"][0]["preview"]["trial_id"] == summary["trials"][0]["trial_id"]
        )
        response = client.get("/api/trials", params={"batch": batch, "include_previews": "true"})
        assert response.status_code == 400
        response = client.get(
            "/api/task-input", params={"batch": batch, "task_id": summary["tasks"][0]["id"]}
        )
        assert response.status_code == 200
        assert response.json()["task"]["id"] == summary["tasks"][0]["id"]
        assert (
            client.get("/api/task-input", params={"batch": batch, "task_id": "missing"}).status_code
            == 404
        )


def test_compact_summary_exposes_only_comparison_identity_controls(workspace):
    query, batch, summary = workspace
    experiment = query.compact_summary(batch)["experiment"]
    for name in (
        "fingerprint_version",
        "task_fingerprints",
        "scoring_fingerprint",
        "policy_version",
        "tools_fingerprint",
        "connection_fingerprint",
        "concurrency",
    ):
        assert experiment[name] == summary["experiment"].get(name)
    assert "suite" not in experiment
    assert "tasks" not in experiment
    assert "connection" not in experiment


async def test_http_batch_excel_download_and_validation(local_server):
    summary = await saved_batch(local_server.query.root, [True, False])
    batch = Path(summary["directory"]).name
    missing_trial = summary["trials"][1]
    record_path = (
        local_server.query.root
        / batch
        / missing_trial["trial_id"]
        / "assessments"
        / missing_trial["assessment_id"]
        / "evaluation_record.json"
    )
    record_path.unlink()

    with httpx.Client(base_url=local_server.url, trust_env=False) as client:
        response = client.get("/api/report.xlsx", params={"batch": batch})
        assert response.status_code == 200
        assert (
            response.headers["content-type"]
            == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        assert (
            response.headers["content-disposition"]
            == f'attachment; filename="{summary["batch_id"]}.xlsx"'
        )
        with ZipFile(BytesIO(response.content)) as workbook:
            sheets = workbook.read("xl/workbook.xml").decode()
            for name in ("Summary", "Tasks", "Graders", "Trials", "Grades", "Outputs"):
                assert f'name="{name}"' in sheets
            strings = workbook.read("xl/sharedStrings.xml").decode()
            assert summary["batch_id"] in strings
            assert summary["tasks"][0]["id"] in strings
            assert "Saved final output is unavailable." in strings

        assert client.get("/api/report.xlsx").status_code == 400
        assert (
            client.get("/api/report.xlsx", params={"batch": batch, "extra": "1"}).status_code == 400
        )
        assert client.get("/api/report.xlsx", params={"batch": "missing"}).status_code == 404
        assert client.get("/api/report.xlsx", params={"batch": "../escape"}).status_code == 403
