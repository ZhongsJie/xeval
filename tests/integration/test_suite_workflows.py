"""Verify explicit Suite selection, offline validation and execution provenance."""

import json
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from tests.integration.test_architecture import CanonicalAgent, task
from tests.integration.test_cli import _files
from tests.unit.evaluation.test_experiments import identity
from xeval.application.comparison import load_batch
from xeval.application.service import run_evaluation
from xeval.cli import app
from xeval.config.errors import ConfigurationError
from xeval.config.suites import load_suite
from xeval.evaluation.regression import compare_results


@pytest.fixture
def suite_source(tmp_path):
    """Create a versioned subset of a Task directory with overlapping tags."""
    source = tmp_path / "tasks"
    source.mkdir()
    for identifier in ("one", "two", "excluded"):
        definition = task().model_dump(mode="json")
        definition.update(id=identifier, tags=["smoke"])
        (source / f"{identifier}.yaml").write_text(yaml.safe_dump(definition))
    suites = tmp_path / "suites"
    suites.mkdir()
    path = suites / "smoke.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "kind": "suite",
                "id": "smoke",
                "version": "1",
                "owner": "maintainers",
                "purpose": "smoke",
                "tasks": [
                    {"id": "two", "path": "../tasks"},
                    {"id": "one", "path": "../tasks/one.yaml"},
                ],
            }
        )
    )
    return path


def test_suite_resolves_explicit_members_and_paths_independent_of_cwd(
    suite_source, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path.parent)
    definition, tasks = load_suite(suite_source)
    assert definition.owner == "maintainers" and definition.version == "1"
    assert [selected.id for selected in tasks] == ["two", "one"]
    result = CliRunner().invoke(app, ["suite", "show", str(suite_source), "--json"])
    assert result.exit_code == 0, result.output
    assert [selected["id"] for selected in json.loads(result.stdout)["tasks"]] == ["two", "one"]
    result = CliRunner().invoke(app, ["suite", "validate", str(suite_source), "--json"])
    assert json.loads(result.stdout) == {"valid": True, "suite_id": "smoke", "count": 2}


@pytest.mark.parametrize(
    "damage", ["missing", "duplicate", "empty", "owner", "version", "purpose", "invalid_unselected"]
)
def test_suite_invalid_membership_and_sources_are_rejected(suite_source, damage):
    value = yaml.safe_load(suite_source.read_text())
    if damage == "missing":
        value["tasks"][0]["id"] = "absent"
    elif damage == "duplicate":
        value["tasks"].append(value["tasks"][0])
    elif damage == "empty":
        value["tasks"] = []
    elif damage in {"owner", "version"}:
        value[damage] = " "
    elif damage == "purpose":
        value["purpose"] = "unsupported"
    else:
        (suite_source.parent.parent / "tasks" / "excluded.yaml").write_text("invalid: true\n")
    suite_source.write_text(yaml.safe_dump(value))
    with pytest.raises(ConfigurationError):
        load_suite(suite_source)
    result = CliRunner().invoke(app, ["suite", "validate", str(suite_source), "--json"])
    assert result.exit_code == 2 and not result.stdout


def test_run_suite_saves_exact_definition_and_rejects_tag_subset(
    suite_source, tmp_path, monkeypatch
):
    _, config = _files(tmp_path, [])

    async def execute(tasks, options, config, output, **kwargs):
        """Keep the real application pipeline while replacing only remote transport."""
        kwargs["experiment"] = identity()
        return await run_evaluation(
            tasks, options, config, output, lambda _: CanonicalAgent(), **kwargs
        )

    monkeypatch.setattr("xeval.cli.evaluation.run_evaluation", execute)
    output = tmp_path / "output"
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--suite",
            str(suite_source),
            "--config",
            str(config),
            "--output",
            str(output),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)
    assert [selected["id"] for selected in summary["tasks"]] == ["two", "one"]
    saved = json.loads((Path(summary["directory"]) / "suite.json").read_text())
    assert saved["definition"] == summary["experiment"]["suite"]
    assert set(saved["task_fingerprints"]) == {"one", "two"}
    baseline = load_batch(Path(summary["directory"]))
    assert compare_results(baseline, baseline).status == "comparable"
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--suite",
            str(suite_source),
            "--tag",
            "smoke",
            "--output",
            str(tmp_path / "rejected"),
            "--json",
        ],
    )
    assert result.exit_code == 2 and not result.stdout
    assert "membership is fixed" in result.stderr
    assert not list((tmp_path / "rejected").rglob("summary.json"))


async def test_suite_version_changes_block_controlled_comparison(suite_source, tmp_path):
    from tests.integration.test_architecture import connection
    from xeval.domain.tasks import BatchOptions

    definition, tasks = load_suite(suite_source)
    batches = []
    for version in ("1", "2"):
        summary = await run_evaluation(
            tasks,
            BatchOptions(),
            connection(),
            tmp_path,
            lambda _: CanonicalAgent(),
            experiment=identity(),
            suite=definition.model_copy(update={"version": version}),
        )
        batches.append(load_batch(Path(summary["directory"])))
    result = compare_results(*batches)
    assert result.status == "not_comparable" and "suite.version" in result.differences


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--task", "tasks", "--suite", "suite.yaml"],
        ["tasks"],
        ["--suite", "suite.yaml", "--tag", "smoke"],
    ],
)
def test_run_requires_one_explicit_source_before_io(tmp_path, monkeypatch, arguments):
    def forbidden(*args, **kwargs):
        """Reject source reads or runtime acquisition for invalid CLI combinations."""
        raise AssertionError("Invalid source options must fail before I/O")

    monkeypatch.setattr("xeval.cli.evaluation.load_tasks", forbidden)
    monkeypatch.setattr("xeval.cli.evaluation.load_suite", forbidden)
    monkeypatch.setattr("xeval.cli.evaluation.load_config", forbidden)
    output = tmp_path / "must-not-exist"
    result = CliRunner().invoke(app, ["run", *arguments, "--output", str(output), "--json"])
    assert result.exit_code == 2 and not result.stdout, result.output
    assert not output.exists()


@pytest.mark.parametrize("wrong_source", ["suite_as_task", "task_as_suite", "suite_directory"])
def test_run_does_not_infer_or_switch_source_type(
    suite_source, tmp_path, monkeypatch, wrong_source
):
    def forbidden(*args, **kwargs):
        """Prevent configuration or network use after source validation fails."""
        raise AssertionError("Wrong source types must fail before runtime acquisition")

    monkeypatch.setattr("xeval.cli.evaluation.load_config", forbidden)
    arguments = {
        "suite_as_task": ["--task", str(suite_source)],
        "task_as_suite": ["--suite", str(tmp_path / "tasks" / "one.yaml")],
        "suite_directory": ["--suite", str(suite_source.parent)],
    }[wrong_source]
    output = tmp_path / "output"
    result = CliRunner().invoke(app, ["run", *arguments, "--output", str(output), "--json"])
    assert result.exit_code == 2 and not result.stdout, result.output
    assert not list(output.rglob("summary.json"))
    assert "Invalid Suite" in result.stderr or "invalid task" in result.stderr


def test_run_help_explains_task_and_suite_options():
    result = CliRunner().invoke(app, ["run", "--help"], color=False)
    assert result.exit_code == 0
    assert "--task" in result.stdout and "--suite" in result.stdout
    assert "mutually exclusive" in result.stdout


@pytest.mark.parametrize(
    "name,identifier",
    [("demo-smoke", "demo-directory-lookup"), ("fixture-smoke", "fixture-answer")],
)
def test_repository_suites_resolve_cases_inside_examples(name, identifier):
    source = Path("examples/suites") / f"{name}.yaml"
    suite, tasks = load_suite(source)
    assert [task.id for task in tasks] == [identifier]
    assert suite.id == name
    member = (source.parent / suite.tasks[0].path).resolve()
    assert member.is_relative_to(Path("examples").resolve())
    assert member.exists()
