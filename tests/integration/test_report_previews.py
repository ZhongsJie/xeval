"""Verify bounded list content, full Task reliability and source isolation."""

from pathlib import Path

import pytest

from tests.regression_helpers import saved_batch
from xeval.application.queries import ReportQuery
from xeval.storage.artifacts import read_json_object, write_json


async def test_list_previews_show_full_task_reliability_before_filtering(tmp_path):
    summary = await saved_batch(tmp_path, [True, True, False])
    query = ReportQuery(tmp_path)
    page = query.trials(Path(summary["directory"]).name, evaluation="failed", limit=1)
    assert page["total"] == 1
    row = page["items"][0]
    assert "Question" in row["input"]
    assert row["output"] == "Different answer"
    assert row["output_error"] is None
    assert row["scoring"][0]["score"] == 0
    assert row["scoring"][0]["status"] == "failed"
    assert row["scoring"][0]["reason"]
    assert "grades" not in row and "turns" not in row
    metric = page["task_reliability"][row["task_id"]]
    assert metric["started"] == 3 and metric["passed"] == 2
    estimate = next(value for value in metric["estimates"] if value["k"] == 2)
    assert estimate["all_started"]["pass_at_k"] == 1
    assert estimate["all_started"]["pass_pow_k"] == pytest.approx(1 / 3)


async def test_list_reads_only_selected_output_records_and_keeps_sources_unchanged(
    tmp_path, monkeypatch
):
    summary = await saved_batch(tmp_path, [True, True, True])
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    reads = []

    def tracked(path):
        """Record actual artifact reads while exercising canonical validation."""
        reads.append(path)
        return read_json_object(path)

    monkeypatch.setattr("xeval.application.queries.read_json_object", tracked)
    query = ReportQuery(tmp_path)
    result = query.trials(Path(summary["directory"]).name, offset=1, limit=1)
    assert result["items"][0]["trial_id"] == summary["trials"][1]["trial_id"]
    assert [path.name for path in reads] == ["summary.json", "evaluation_record.json"]
    assert summary["trials"][1]["trial_id"] in str(reads[1])
    assert all(path.read_bytes() == value for path, value in before.items())


@pytest.mark.parametrize("damage", ["missing", "malformed", "outside"])
async def test_unavailable_output_isolated_to_its_row(tmp_path, damage):
    summary = await saved_batch(tmp_path, [True, True])
    batch = Path(summary["directory"])
    trial = summary["trials"][0]
    record = (
        batch
        / trial["trial_id"]
        / "assessments"
        / trial["assessment_id"]
        / "evaluation_record.json"
    )
    if damage == "missing":
        record.unlink()
    elif damage == "malformed":
        record.write_text('{"secret-payload": broken}')
    else:
        outside = tmp_path.parent / (tmp_path.name + "-outside.json")
        outside.write_text('{"secret-payload": true}')
        record.unlink()
        record.symlink_to(outside)
    result = ReportQuery(tmp_path).trials(batch.name)
    first, second = result["items"]
    assert first["output"] is None and first["output_error"]
    assert second["output"] == "Observed answer" and second["output_error"] is None
    assert "secret-payload" not in str(result)
    assert "scoring" in first


async def test_list_bounds_previews_and_distinguishes_empty_output(tmp_path):
    summary = await saved_batch(tmp_path, [True, True])
    batch = Path(summary["directory"])
    summary["tasks"][0]["input"]["turns"][0]["prompt"] = "Long input " * 200
    write_json(batch / "summary.json", summary)
    for trial, value in zip(summary["trials"], ["Long output " * 200, ""], strict=True):
        path = (
            batch
            / trial["trial_id"]
            / "assessments"
            / trial["assessment_id"]
            / "evaluation_record.json"
        )
        record = read_json_object(path)
        record["output"] = value
        write_json(path, record)
    first, second = ReportQuery(tmp_path).trials(batch.name)["items"]
    assert len(first["input"]) == len(first["output"]) == 800
    assert first["input_truncated"] and first["output_truncated"]
    assert second["output"] == "" and not second["output_truncated"]
    assert second["output_error"] is None


async def test_regrade_list_uses_selected_assessment_and_enforces_root(tmp_path):
    from xeval.application.regrading import regrade

    summary = await saved_batch(tmp_path, [True])
    regraded = await regrade(Path(summary["directory"]))
    path = Path(regraded["directory"])
    trial = regraded["trials"][0]
    original = Path(summary["directory"]) / trial["trial_id"]
    selected = original / "assessments" / trial["assessment_id"] / "evaluation_record.json"
    record = read_json_object(selected)
    record["output"] = "Selected assessment output"
    write_json(selected, record)
    row = ReportQuery(tmp_path).trials(path.relative_to(tmp_path).as_posix())["items"][0]
    assert row["output"] == "Selected assessment output"
    limited = ReportQuery(path).trials(".")["items"][0]
    assert limited["output"] is None and "outside" in limited["output_error"]
