"""Verify offline comparison and fail-closed CI gates over actual saved batches."""

import json
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from tests.regression_helpers import rewrite_summary, saved_batch
from xeval.application.comparison import load_batch
from xeval.cli import app
from xeval.domain.regression import GatePolicy
from xeval.evaluation.regression import compare_results, evaluate_gate
from xeval.storage.artifacts import write_json


async def test_comparison_reports_task_regressions_recoveries_scores_and_mean_usage(tmp_path):
    baseline = await saved_batch(tmp_path, [True, True, False, False], members=2, tokens=10)
    candidate = await saved_batch(
        tmp_path, [True, False, True, True], members=2, tokens=15, target_version="agent-v2"
    )
    result = compare_results(
        load_batch(Path(baseline["directory"])),
        load_batch(Path(candidate["directory"])),
        "target_version",
    )
    assert result.status == "comparable" and result.quality_status == "mixed"
    first, second = result.tasks
    assert first.change == "regressed" and first.delta["pass_rate"] == -0.5
    assert second.change == "recovered" and second.delta["pass_rate"] == 1.0
    assert list(first.score_delta.values()) == [-0.5]
    assert first.delta["mean_agent_tokens"] == 5.0
    assert result.aggregate["baseline"].pass_rate == 0.5
    assert result.macro_pass_rate["candidate"] == 0.75
    assert first.baseline.started == first.baseline.planned == 2


async def test_gate_success_and_comparison_preserve_inputs_without_network(tmp_path, monkeypatch):
    baseline = await saved_batch(tmp_path, [True, True])
    candidate = await saved_batch(tmp_path, [True, True], target_version="agent-v2")
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    policy = tmp_path / "gate.yaml"
    policy.write_text("schema_version: 1\ncritical_tasks: [task-1]\nmin_trials_per_task: 2\n")

    def forbidden(*args, **kwargs):
        """Reject network acquisition by offline result commands."""
        raise AssertionError("Offline commands cannot create network clients")

    monkeypatch.setattr("httpx.AsyncClient", forbidden)
    output = tmp_path / "reports" / "gate.json"
    runner = CliRunner()
    args = [baseline["directory"], candidate["directory"], "--variable", "target_version"]
    result = runner.invoke(
        app, ["gate", *args, "--policy", str(policy), "--output", str(output), "--json"]
    )
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["status"] == "passed"
    assert json.loads(output.read_text()) == report
    assert all(path.read_bytes() == data for path, data in before.items())
    result = runner.invoke(app, ["compare", *args, "--json"])
    assert result.exit_code == 0 and json.loads(result.stdout)["quality_status"] == "unchanged"


async def test_failed_gate_saves_report_and_respects_critical_tasks(tmp_path):
    baseline = await saved_batch(tmp_path, [True, True])
    candidate = await saved_batch(tmp_path, [True, False])
    policy = tmp_path / "gate.yaml"
    policy.write_text(
        "schema_version: 1\nmin_pass_rate: 0.5\nmax_regressed_tasks: 1\ncritical_tasks: [task-1]\n"
    )
    output = tmp_path / "failed.json"
    result = CliRunner().invoke(
        app,
        [
            "gate",
            baseline["directory"],
            candidate["directory"],
            "--policy",
            str(policy),
            "--output",
            str(output),
            "--json",
        ],
    )
    assert result.exit_code == 1, result.output
    report = json.loads(output.read_text())
    assert report["status"] == "failed"
    assert [check["name"] for check in report["checks"] if check["status"] == "failed"] == [
        "critical.task-1"
    ]


@pytest.mark.parametrize("condition", ["environment", "fingerprint", "definition", "suite"])
async def test_incomparable_batches_never_produce_quality_improvement(tmp_path, condition):
    baseline = await saved_batch(tmp_path, [False])
    candidate = await saved_batch(tmp_path, [True])
    if condition == "environment":
        candidate["experiment"]["identity"]["environment_version"] = None
    elif condition == "fingerprint":
        candidate["experiment"]["fingerprint_version"] = None
    elif condition == "definition":
        candidate["experiment"]["task_fingerprints"]["task-1"] = "changed"
    else:
        candidate["trials"][0]["task_fingerprint"] = "changed"
    rewrite_summary(candidate)
    result = evaluate_gate(
        load_batch(Path(baseline["directory"])),
        load_batch(Path(candidate["directory"])),
        GatePolicy(schema_version=1),
    )
    assert result.status == "not_comparable"
    assert result.comparison.quality_status == "not_comparable"
    assert result.comparison.tasks[0].change in {"inconclusive", "definition_changed"}


@pytest.mark.parametrize("condition", ["unstarted", "empty", "unknown", "regrade", "small"])
async def test_incomplete_or_nonindependent_samples_do_not_pass(tmp_path, condition):
    baseline = await saved_batch(tmp_path, [True, True])
    candidate = await saved_batch(tmp_path, [True, True])
    if condition == "unstarted":
        candidate["trials"].pop()
    elif condition == "empty":
        candidate["trials"] = []
    elif condition == "unknown":
        baseline["trials"][0]["evaluation_status"] = "indeterminate"
        rewrite_summary(baseline)
    elif condition == "regrade":
        candidate["operation"] = "regrade"
    rewrite_summary(candidate)
    policy = GatePolicy(schema_version=1, min_trials_per_task=3 if condition == "small" else 1)
    report = evaluate_gate(
        load_batch(Path(baseline["directory"])), load_batch(Path(candidate["directory"])), policy
    )
    assert report.status == "insufficient_evidence"
    assert any(check.status == "insufficient_evidence" for check in report.checks)


async def test_candidate_unknown_threshold_is_explicit_and_conservative(tmp_path):
    baseline = await saved_batch(tmp_path, [True, True])
    candidate = await saved_batch(tmp_path, [True, True])
    candidate["trials"][0]["assessment_status"] = "error"
    rewrite_summary(candidate)
    left, right = [load_batch(Path(value["directory"])) for value in (baseline, candidate)]
    assert evaluate_gate(left, right, GatePolicy(schema_version=1)).status == "failed"
    tolerant = GatePolicy(
        schema_version=1, min_pass_rate=0.5, max_unknown_rate=0.5, max_regressed_tasks=1
    )
    report = evaluate_gate(left, right, tolerant)
    assert report.status == "passed"
    assert report.comparison.quality_status == "insufficient_evidence"
    assert report.comparison.aggregate["candidate"].unknown_rate == 0.5


@pytest.mark.parametrize(
    "tokens,limit,status",
    [(None, 0.2, "insufficient_evidence"), (20, 0.2, "failed"), (10, 0.0, "passed")],
)
async def test_usage_gate_requires_complete_coverage_and_bounds_growth(
    tmp_path, tokens, limit, status
):
    baseline = await saved_batch(tmp_path, [True, True], tokens=10)
    candidate = await saved_batch(tmp_path, [True, True], tokens=tokens)
    report = evaluate_gate(
        load_batch(Path(baseline["directory"])),
        load_batch(Path(candidate["directory"])),
        GatePolicy(schema_version=1, max_mean_agent_tokens_increase_ratio=limit),
    )
    assert report.status == status
    metric = report.comparison.aggregate["candidate"]
    assert metric.agent_token_coverage == (0 if tokens is None else 2)
    assert metric.mean_agent_tokens == tokens


async def test_repeats_compare_means_and_partial_usage_never_becomes_a_total(tmp_path):
    baseline = await saved_batch(tmp_path, [True], tokens=10)
    candidate = await saved_batch(tmp_path, [True, True], tokens=10)
    left = load_batch(Path(baseline["directory"]))
    right = load_batch(Path(candidate["directory"]))
    assert compare_results(left, right).tasks[0].delta["mean_agent_tokens"] == 0
    candidate["trials"][0]["token_usage"]["total_tokens"] = None
    rewrite_summary(candidate)
    metrics = compare_results(left, load_batch(Path(candidate["directory"]))).tasks[0].candidate
    assert metrics.mean_agent_tokens is None and metrics.agent_token_coverage == 1


@pytest.mark.parametrize(
    "damage", ["duplicate", "undeclared", "counts", "plans", "graders", "mixed", "repeat", "policy"]
)
async def test_damaged_summaries_fail_without_writing_a_report(tmp_path, damage):
    summary = await saved_batch(tmp_path, [True, True])
    if damage == "duplicate":
        summary["trials"][1] = summary["trials"][0]
    elif damage == "undeclared":
        summary["trials"][0]["task_id"] = "missing"
    elif damage == "counts":
        summary["passed"] = 0
    elif damage == "plans":
        summary["tasks"].append(summary["tasks"][0])
    elif damage == "graders":
        summary["trials"][0]["grades"] *= 2
    elif damage == "repeat":
        summary["experiment"]["repeat"] = 3
    elif damage == "policy":
        summary["trials"][0]["policy_version"] = "different"
    else:
        summary["trials"][0]["grader_fingerprint"] = "different"
    write_json(Path(summary["directory"]) / "summary.json", summary)
    output = tmp_path / "must-not-exist.json"
    result = CliRunner().invoke(
        app,
        ["compare", summary["directory"], summary["directory"], "--output", str(output), "--json"],
    )
    assert result.exit_code == 2 and not result.stdout, result.output
    assert not output.exists()


@pytest.mark.parametrize(
    "policy",
    [
        {},
        {"schema_version": 1, "min_pass_rate": 2},
        {"schema_version": 1, "max_unknown_rate": True},
        {"schema_version": 1, "critical_tasks": ["missing"]},
        {"schema_version": 1, "min_trials_per_task": 0},
    ],
)
async def test_invalid_gate_policies_return_configuration_error(tmp_path, policy):
    summary = await saved_batch(tmp_path, [True])
    path = tmp_path / "policy.yaml"
    path.write_text(yaml.safe_dump(policy))
    output = tmp_path / "report.json"
    result = CliRunner().invoke(
        app,
        [
            "gate",
            summary["directory"],
            summary["directory"],
            "--policy",
            str(path),
            "--output",
            str(output),
            "--json",
        ],
    )
    assert result.exit_code == 2 and not result.stdout
    assert not output.exists()


async def test_output_cannot_overwrite_source_artifacts_or_policy(tmp_path):
    summary = await saved_batch(tmp_path, [True])
    policy = tmp_path / "policy.yaml"
    policy.write_text("schema_version: 1\n")
    for output in (
        Path(summary["directory"]) / "summary.json",
        Path(summary["directory"]) / "new.json",
        policy,
    ):
        result = CliRunner().invoke(
            app,
            [
                "gate",
                summary["directory"],
                summary["directory"],
                "--policy",
                str(policy),
                "--output",
                str(output),
                "--json",
            ],
        )
        assert result.exit_code == 2 and not result.stdout
    assert policy.read_text() == "schema_version: 1\n"


async def test_same_captured_samples_cannot_pass_as_independent_runs(tmp_path):
    summary = await saved_batch(tmp_path, [True])
    batch = load_batch(Path(summary["directory"]))
    report = evaluate_gate(batch, batch, GatePolicy(schema_version=1))
    assert report.status == "insufficient_evidence"
    assert any(check.name == "independent_samples" for check in report.checks)


@pytest.mark.parametrize(
    "left,right,status",
    [
        (10.0, 12.0, "passed"),
        (10.0, 13.0, "failed"),
        (0.0, 0.0, "passed"),
        (0.0, 1.0, "insufficient_evidence"),
    ],
)
async def test_duration_growth_threshold_and_zero_baseline_are_explicit(
    tmp_path, left, right, status
):
    baseline = await saved_batch(tmp_path, [True])
    candidate = await saved_batch(tmp_path, [True])
    for summary, duration in ((baseline, left), (candidate, right)):
        summary["trials"][0]["duration"] = duration
        rewrite_summary(summary)
    report = evaluate_gate(
        load_batch(Path(baseline["directory"])),
        load_batch(Path(candidate["directory"])),
        GatePolicy(schema_version=1, max_mean_duration_increase_ratio=0.2),
    )
    assert report.status == status


async def test_added_and_removed_tasks_are_reported_without_pooled_quality_claim(tmp_path):
    baseline = await saved_batch(tmp_path, [True])
    candidate = await saved_batch(tmp_path, [True, True], members=2)
    left, right = [load_batch(Path(value["directory"])) for value in (baseline, candidate)]
    assert compare_results(left, right).tasks[1].change == "added"
    assert compare_results(right, left).tasks[1].change == "removed"
    assert compare_results(left, right).quality_status == "not_comparable"


async def test_model_score_and_usage_changes_use_saved_assessments(tmp_path):
    from tests.integration.test_architecture import CanonicalAgent, connection, task
    from tests.unit.evaluation.test_experiments import identity
    from xeval.application.service import run_evaluation
    from xeval.domain.events import TokenUsage
    from xeval.domain.tasks import BatchOptions, LLMGrader
    from xeval.evaluation.model_client import ModelAssessment, ModelEvaluationVerdict

    class Model:
        """Return deterministic model judgments without connecting to any service."""

        def __init__(self, score, tokens):
            """Bind a fixture's scored verdict and optional reported usage."""
            self.score = score
            self.tokens = tokens

        def snapshot(self):
            """Keep the same model identity while varying observed outcomes."""
            return {"model": "fixture-model"}

        async def assess(self, request):
            """Exercise the real model runner and saved assessment contract."""
            verdict = ModelEvaluationVerdict(
                status="scored", score=self.score, reason="Fixture verdict"
            )
            return ModelAssessment(
                verdict=verdict,
                raw_output=verdict.model_dump_json(),
                token_usage=TokenUsage(total_tokens=self.tokens),
                model="fixture-model",
                duration=0.1,
            )

    selected = task()
    selected.graders = [LLMGrader(id="quality", type="llm", evaluator="GoalAccuracy")]
    batches = []
    for score, tokens in ((0.9, 10), (0.8, 12), (0.8, None)):
        summary = await run_evaluation(
            [selected],
            BatchOptions(),
            connection(),
            tmp_path,
            lambda _: CanonicalAgent(),
            evaluation_model=Model(score, tokens),
            experiment=identity(),
        )
        batches.append(load_batch(Path(summary["directory"])))
    report = compare_results(batches[0], batches[1])
    assert report.tasks[0].score_delta["quality"] == pytest.approx(-0.1)
    assert report.tasks[0].delta["mean_model_tokens"] == 2
    policy = GatePolicy(schema_version=1, max_mean_model_tokens_increase_ratio=0.1)
    assert evaluate_gate(batches[0], batches[1], policy).status == "failed"
    assert evaluate_gate(batches[0], batches[2], policy).status == "insufficient_evidence"


async def test_ci_summary_artifacts_do_not_require_original_execution_directories(tmp_path):
    source = tmp_path / "source"
    paths = []
    for name in ("baseline", "candidate"):
        summary = await saved_batch(source, [True])
        directory = tmp_path / "artifacts" / name
        directory.mkdir(parents=True)
        write_json(directory / "summary.json", summary)
        paths.append(directory)
    source.rename(tmp_path / "archived-source")
    policy = tmp_path / "policy.yaml"
    policy.write_text("schema_version: 1\n")
    result = CliRunner().invoke(
        app, ["gate", str(paths[0]), str(paths[1]), "--policy", str(policy), "--json"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["status"] == "passed"


async def test_deferred_grading_cannot_pass_even_a_permissive_gate(tmp_path):
    baseline = await saved_batch(tmp_path, [True])
    candidate = await saved_batch(tmp_path, [True])
    candidate["trials"][0].update(
        assessment_status="skipped", evaluation_status="not_evaluated", grades=[]
    )
    rewrite_summary(candidate)
    report = evaluate_gate(
        load_batch(Path(baseline["directory"])),
        load_batch(Path(candidate["directory"])),
        GatePolicy(schema_version=1, min_pass_rate=0, max_unknown_rate=1, max_regressed_tasks=1),
    )
    assert report.status == "insufficient_evidence"
    assert any(
        check.name == "candidate.grading" and check.status == "insufficient_evidence"
        for check in report.checks
    )
