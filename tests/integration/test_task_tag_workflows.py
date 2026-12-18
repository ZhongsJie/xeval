"""Exercise tag selection, saved metadata and historical scoring compatibility."""

import json
from pathlib import Path

import httpx
import pytest
import yaml
from typer.testing import CliRunner

from tests.integration.test_architecture import CanonicalAgent, connection, task
from tests.integration.test_cli import _files, _sse, _transport
from tests.unit.evaluation.test_experiments import identity
from xeval.application.queries import ReportQuery
from xeval.application.regrading import regrade
from xeval.application.service import run_evaluation
from xeval.cli import app
from xeval.domain.identity import content_fingerprint
from xeval.domain.tasks import BatchOptions
from xeval.evaluation.experiments import compare_experiments, experiment_manifest
from xeval.storage.artifacts import read_json_object


@pytest.fixture
def tagged_suite(tmp_path):
    """Write three tasks with overlapping tags, leaving configuration separate."""
    suite = tmp_path / "suite"
    suite.mkdir()
    for identifier, tags in [("both", ["smoke", "人员"]), ("one", ["smoke"]), ("none", [])]:
        definition = task().model_dump(mode="json")
        definition.update(id=identifier, tags=tags)
        (suite / f"{identifier}.yaml").write_text(yaml.safe_dump(definition), encoding="utf-8")
    return suite


def test_catalog_lists_tags_and_combines_search_with_exact_tags(tagged_suite):
    runner = CliRunner()
    result = runner.invoke(
        app, ["task", "list", str(tagged_suite), "--tag", "smoke", "--tag", "人员", "--json"]
    )
    assert result.exit_code == 0, result.output
    rows = json.loads(result.stdout)["tasks"]
    assert [(row["id"], row["tags"]) for row in rows] == [("both", ["smoke", "人员"])]
    result = runner.invoke(
        app, ["task", "list", str(tagged_suite), "--tag", "smoke", "--search", "one", "--json"]
    )
    assert [row["id"] for row in json.loads(result.stdout)["tasks"]] == ["one"]
    result = runner.invoke(app, ["task", "list", str(tagged_suite), "--tag", "missing", "--json"])
    assert result.exit_code == 0 and json.loads(result.stdout) == {"tasks": []}
    result = runner.invoke(app, ["task", "list", str(tagged_suite)])
    assert result.exit_code == 0 and "Tags" in result.stdout and "smoke" in result.stdout
    result = runner.invoke(app, ["task", "show", str(tagged_suite), "--id", "both", "--json"])
    assert json.loads(result.stdout)["tags"] == ["smoke", "人员"]


@pytest.mark.parametrize("damage", ["invalid", "duplicate"])
@pytest.mark.parametrize("command", [["task", "list"], ["run"]])
def test_tag_filter_does_not_hide_invalid_or_duplicate_tasks(tagged_suite, command, damage):
    path = tagged_suite / "none.yaml"
    value = yaml.safe_load(path.read_text())
    if damage == "invalid":
        value["tags"] = [123]
    else:
        value["id"] = "both"
    path.write_text(yaml.safe_dump(value))
    arguments = [*command, str(tagged_suite), "--tag", "smoke", "--json"]
    if command == ["run"]:
        arguments.insert(1, "--task")
        arguments.extend(["--output", str(tagged_suite.parent / "results")])
    result = CliRunner().invoke(app, arguments)
    assert result.exit_code == 2 and not result.stdout
    assert "invalid task" in result.stderr or "unique" in result.stderr


def test_run_selects_tags_before_execution_and_persists_metadata(
    tmp_path, tagged_suite, monkeypatch
):
    _, config = _files(tmp_path, [])
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve one completed trial through the real CLI and adapter pipeline."""
        requests.append(request)
        if request.url.path.endswith("sessionId"):
            return httpx.Response(200, json={"success": True, "data": {"sessionId": "session"}})
        if request.method == "POST":
            return httpx.Response(200, json={"success": True})
        return httpx.Response(
            200,
            text=_sse(
                {"type": "chat", "content": "Observed answer", "eventId": "answer"},
                {"type": "end", "eventId": "end"},
            ),
        )

    _transport(monkeypatch, handler)
    output = tmp_path / "results"
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--task",
            str(tagged_suite),
            "--tag",
            "smoke",
            "--tag",
            "人员",
            "--config",
            str(config),
            "--output",
            str(output),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)
    assert summary["planned"] == summary["started"] == summary["passed"] == 1
    assert summary["tasks"][0]["id"] == "both"
    assert summary["tasks"][0]["tags"] == ["smoke", "人员"]
    query = ReportQuery(output)
    batch = Path(summary["directory"]).name
    detail = query.detail(batch, summary["trials"][0]["trial_id"])
    assert detail["task"]["tags"] == ["smoke", "人员"]
    assert query.summary(batch)["tasks"][0]["tags"] == ["smoke", "人员"]
    assert "tags" not in "".join(request.content.decode() for request in requests)


@pytest.mark.parametrize("tag", ["missing", " "])
def test_run_no_match_or_invalid_filter_fails_before_config_or_network(
    tmp_path, tagged_suite, monkeypatch, tag
):
    def forbidden(*args, **kwargs):
        """Ensure selection failure never acquires runtime settings or clients."""
        raise AssertionError("Selection must finish before configuration and network")

    monkeypatch.setattr("xeval.cli.evaluation.load_config", forbidden)
    monkeypatch.setattr("httpx.AsyncClient", forbidden)
    output = tmp_path / "output"
    result = CliRunner().invoke(
        app, ["run", "--task", str(tagged_suite), "--tag", tag, "--output", str(output), "--json"]
    )
    assert result.exit_code == 2 and not result.stdout
    assert not list(output.rglob("summary.json"))
    assert sorted(path.name for path in output.iterdir()) == ["run.log"]


async def test_tags_do_not_change_execution_or_experiment_fingerprints(tmp_path):
    original = task()
    tagged = original.model_copy(update={"tags": ["smoke", "人员"]})
    manifests = [
        experiment_manifest([selected], connection().snapshot(), identity(), None, 1, 1)
        for selected in (original, tagged)
    ]
    assert manifests[0] == manifests[1]
    assert compare_experiments(*manifests).status == "comparable"
    expected = content_fingerprint(original.model_dump(mode="json", exclude={"tags"}))
    for selected in (original, tagged):
        summary = await run_evaluation(
            [selected], BatchOptions(), connection(), tmp_path, lambda _: CanonicalAgent()
        )
        assert summary["trials"][0]["task_fingerprint"] == expected
        assert summary["passed"] == 1


async def test_untagged_saved_artifacts_remain_readable_and_regradable(tmp_path):
    summary = await run_evaluation(
        [task()], BatchOptions(), connection(), tmp_path, lambda _: CanonicalAgent()
    )
    batch = Path(summary["directory"])
    directory = batch / summary["trials"][0]["trial_id"]
    assert "tags" not in read_json_object(directory / "config.json")["task"]
    # Recreate the pre-tags summary shape; execution identity is unchanged.
    del summary["tasks"][0]["tags"]
    (batch / "summary.json").write_text(json.dumps(summary))
    preserved = {path: path.read_bytes() for path in batch.rglob("*.json*")}
    assert ReportQuery(tmp_path).summary(batch.name)["tasks"][0]["tags"] == []
    regraded = await regrade(batch)
    assert regraded["passed"] == 1
    assert regraded["tasks"][0]["tags"] == []
    assert all(path.read_bytes() == value for path, value in preserved.items())
