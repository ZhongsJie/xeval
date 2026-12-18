"""Compare independent batches and apply explicit, evidence-aware quality gates."""

from collections import Counter, defaultdict
from collections.abc import Sequence
from statistics import mean

from xeval.domain.regression import (
    BatchSnapshot,
    GateCheck,
    GatePolicy,
    GateReport,
    RegressionReport,
    TaskComparison,
    TaskMetrics,
)
from xeval.domain.results import TrialResult
from xeval.evaluation.experiments import compare_experiments
from xeval.evaluation.policy import trial_passed

_METRICS = ("pass_rate", "unknown_rate", "mean_duration", "mean_agent_tokens", "mean_model_tokens")


def _metrics(trials: Sequence[TrialResult], planned: int) -> TaskMetrics:
    """Compute descriptive statistics without hiding incomplete sample coverage."""
    count = len(trials)
    passed = sum(trial_passed(trial.model_dump()) for trial in trials)
    failed = sum(
        trial.execution_status == "completed"
        and trial.assessment_status == "completed"
        and trial.evaluation_status == "failed"
        for trial in trials
    )
    agent_tokens = [trial.token_usage.total_tokens for trial in trials]
    model_tokens = []
    scores: dict[str, list[float]] = defaultdict(list)
    grader_ids = set()
    for trial in trials:
        usage = [
            grade.evaluation_model_usage.total_tokens if grade.evaluation_model_usage else None
            for grade in trial.grades
            if grade.grader_type == "llm"
        ]
        model_tokens.append(sum(usage) if all(value is not None for value in usage) else None)
        for grade in trial.grades:
            grader_ids.add(grade.grader_id)
            if grade.score is not None:
                scores[grade.grader_id].append(grade.score)
    agent_values = [value for value in agent_tokens if value is not None]
    model_values = [value for value in model_tokens if value is not None]
    if len({trial.task_id for trial in trials}) > 1:
        grader_ids.clear()
    unknown = planned - passed - failed
    return TaskMetrics(
        planned=planned,
        started=count,
        passed=passed,
        failed=failed,
        unknown=unknown,
        pass_rate=passed / count if count else None,
        unknown_rate=unknown / planned if planned else None,
        execution=dict(Counter(trial.execution_status for trial in trials)),
        assessment=dict(Counter(trial.assessment_status for trial in trials)),
        evaluation=dict(Counter(trial.evaluation_status for trial in trials)),
        mean_duration=mean(trial.duration for trial in trials) if count else None,
        mean_agent_tokens=mean(agent_values) if count and len(agent_values) == count else None,
        mean_model_tokens=mean(model_values) if count and len(model_values) == count else None,
        agent_token_coverage=len(agent_values),
        model_token_coverage=len(model_values),
        scores={
            key: mean(scores[key]) if len(scores[key]) == count else None
            for key in sorted(grader_ids)
        },
        score_coverage={key: len(scores[key]) for key in sorted(grader_ids)},
    )


def _difference(left: float | None, right: float | None) -> float | None:
    return right - left if left is not None and right is not None else None


def _trial_identities(batch: BatchSnapshot, identifier: str) -> set[tuple[str, str, str]]:
    return {
        (trial.task_fingerprint, trial.grader_fingerprint, trial.policy_version)
        for trial in batch.trials
        if trial.task_id == identifier
    }


def compare_results(
    baseline: BatchSnapshot, candidate: BatchSnapshot, variable: str | None = None
) -> RegressionReport:
    """Compare per-Task observations after checking experimental comparability.

    Changes in rates describe the observed samples, not statistical significance.
    Unknown controls, changed definitions, incomplete samples and regrades cannot
    establish a quality improvement. Input batches and source artifacts stay intact.
    """
    controls = compare_experiments(baseline.experiment, candidate.experiment, variable)
    baseline_plans = {task.id: task for task in baseline.tasks}
    candidate_plans = {task.id: task for task in candidate.tasks}
    plans = (baseline_plans, candidate_plans)
    rows = []
    for identifier in sorted(plans[0].keys() | plans[1].keys()):
        metrics = []
        for batch, plan in zip((baseline, candidate), plans, strict=True):
            if identifier in plan:
                trials = [trial for trial in batch.trials if trial.task_id == identifier]
                metrics.append(_metrics(trials, plan[identifier].planned_trials))
            else:
                metrics.append(None)
        left, right = metrics
        changed = baseline.experiment.task_fingerprints.get(
            identifier
        ) != candidate.experiment.task_fingerprints.get(identifier)
        left_identity = _trial_identities(baseline, identifier)
        right_identity = _trial_identities(candidate, identifier)
        if left_identity and right_identity and left_identity != right_identity:
            changed = True
            if "trial_fingerprints" not in controls.differences:
                controls.differences.append("trial_fingerprints")
                controls.status = "not_comparable"
        if left is None:
            change = "added"
        elif right is None:
            change = "removed"
        elif changed:
            change = "definition_changed"
        elif any(
            item.started != item.planned or item.unknown or not item.started for item in metrics
        ):
            change = "inconclusive"
        elif right.pass_rate < left.pass_rate:
            change = "regressed"
        elif right.pass_rate > left.pass_rate:
            change = "recovered"
        else:
            change = "unchanged"
        delta = (
            {key: _difference(getattr(left, key), getattr(right, key)) for key in _METRICS}
            if left is not None and right is not None
            else {}
        )
        score_delta = (
            {
                key: _difference(left.scores.get(key), right.scores.get(key))
                for key in sorted(left.scores.keys() | right.scores.keys())
            }
            if left is not None and right is not None
            else {}
        )
        rows.append(
            TaskComparison(
                task_id=identifier,
                name=(plans[1].get(identifier) or plans[0][identifier]).name,
                change=change,
                baseline=left,
                candidate=right,
                delta=delta,
                score_delta=score_delta,
            )
        )
    if controls.status != "comparable":
        for row in rows:
            if row.change in {"regressed", "recovered", "unchanged"}:
                row.change = "inconclusive"
        quality = "not_comparable"
    elif (
        not rows
        or any(row.change == "inconclusive" for row in rows)
        or any(batch.operation != "run" for batch in (baseline, candidate))
    ):
        quality = "insufficient_evidence"
    else:
        changes = {row.change for row in rows}
        if {"regressed", "recovered"}.issubset(changes):
            quality = "mixed"
        elif "regressed" in changes:
            quality = "regressed"
        elif "recovered" in changes:
            quality = "improved"
        else:
            quality = "unchanged"
    aggregate = {
        name: _metrics(batch.trials, batch.planned)
        for name, batch in (("baseline", baseline), ("candidate", candidate))
    }
    macro = {}
    for side in ("baseline", "candidate"):
        values = [
            getattr(row, side).pass_rate if getattr(row, side) is not None else None for row in rows
        ]
        macro[side] = (
            mean(values) if values and all(value is not None for value in values) else None
        )
    return RegressionReport(
        **controls.model_dump(),
        baseline_batch=baseline.batch_id,
        candidate_batch=candidate.batch_id,
        quality_status=quality,
        tasks=rows,
        experiments={"baseline": baseline.experiment, "candidate": candidate.experiment},
        aggregate=aggregate,
        macro_pass_rate=macro,
    )


def _resource_checks(comparison: RegressionReport, policy: GatePolicy) -> list[GateCheck]:
    """Check optional growth limits without treating missing usage as zero."""
    checks = []
    for metric in ("mean_duration", "mean_agent_tokens", "mean_model_tokens"):
        limit = getattr(policy, f"max_{metric}_increase_ratio")
        if limit is None:
            continue
        left = getattr(comparison.aggregate["baseline"], metric)
        right = getattr(comparison.aggregate["candidate"], metric)
        if left is None or right is None or (left == 0 and right != 0):
            checks.append(
                GateCheck(
                    name=metric,
                    status="insufficient_evidence",
                    reason="Growth needs full coverage; baseline must be positive or both zero",
                    limit=limit,
                )
            )
            continue
        growth = (right - left) / left if left else 0.0
        checks.append(
            GateCheck(
                name=metric,
                status="passed" if growth <= limit else "failed",
                reason="Mean resource growth must remain within the limit",
                actual=growth,
                limit=limit,
            )
        )
    return checks


def evaluate_gate(
    baseline: BatchSnapshot,
    candidate: BatchSnapshot,
    policy: GatePolicy,
    variable: str | None = None,
) -> GateReport:
    """Apply thresholds only to comparable, fully executed independent samples.

    Baseline unknown verdicts prevent a reliable regression decision. Candidate
    unknowns count conservatively as non-passes and are bounded by policy.
    Missing sample/usage coverage prevents passing; no metric is silently skipped.
    """
    comparison = compare_results(baseline, candidate, variable)
    members = {task.id for task in candidate.tasks}
    if set(policy.critical_tasks) - members:
        raise ValueError("Critical Task IDs must belong to the candidate Suite")
    checks = []
    if comparison.status != "comparable":
        checks.append(
            GateCheck(
                name="comparability",
                status="not_comparable",
                reason="Experimental controls differ or are unknown",
            )
        )
    else:
        baseline_trials = {trial.trial_id for trial in baseline.trials}
        candidate_trials = {trial.trial_id for trial in candidate.trials}
        if baseline.batch_id == candidate.batch_id or baseline_trials & candidate_trials:
            checks.append(
                GateCheck(
                    name="independent_samples",
                    status="insufficient_evidence",
                    reason="Baseline and candidate must use independent captured Trials",
                )
            )
        for name, batch in (("baseline", baseline), ("candidate", candidate)):
            if any(trial.assessment_status == "skipped" for trial in batch.trials):
                checks.append(
                    GateCheck(
                        name=f"{name}.grading",
                        status="insufficient_evidence",
                        reason="Deferred grading cannot establish a quality gate verdict",
                    )
                )
            if batch.operation != "run":
                checks.append(
                    GateCheck(
                        name=f"{name}.operation",
                        status="insufficient_evidence",
                        reason="Regrades are not independent execution samples",
                    )
                )
        if not comparison.tasks:
            checks.append(
                GateCheck(
                    name="samples",
                    status="insufficient_evidence",
                    reason="No Task samples are available",
                )
            )
        for row in comparison.tasks:
            for name in ("baseline", "candidate"):
                metrics = getattr(row, name)
                sufficient = (
                    metrics is not None
                    and metrics.started == metrics.planned
                    and metrics.started >= policy.min_trials_per_task
                )
                checks.append(
                    GateCheck(
                        name=f"{row.task_id}.{name}.samples",
                        status="passed" if sufficient else "insufficient_evidence",
                        reason="All planned samples must complete and meet the minimum count",
                        actual=metrics.started if metrics else 0,
                        limit=policy.min_trials_per_task,
                    )
                )
            if row.baseline is not None and row.baseline.unknown:
                checks.append(
                    GateCheck(
                        name=f"{row.task_id}.baseline.unknown",
                        status="insufficient_evidence",
                        reason="Baseline contains inconclusive results",
                    )
                )
        current = comparison.aggregate["candidate"]
        for name, actual, limit, passed in (
            (
                "min_pass_rate",
                current.pass_rate,
                policy.min_pass_rate,
                current.pass_rate is not None and current.pass_rate >= policy.min_pass_rate,
            ),
            (
                "max_unknown_rate",
                current.unknown_rate,
                policy.max_unknown_rate,
                current.unknown_rate is not None
                and current.unknown_rate <= policy.max_unknown_rate,
            ),
        ):
            checks.append(
                GateCheck(
                    name=name,
                    status="passed" if passed else "failed",
                    reason="Candidate must satisfy the configured rate",
                    actual=actual,
                    limit=limit,
                )
            )
        regressions = sum(
            row.delta.get("pass_rate") is not None and row.delta["pass_rate"] < 0
            for row in comparison.tasks
        )
        checks.append(
            GateCheck(
                name="max_regressed_tasks",
                status="passed" if regressions <= policy.max_regressed_tasks else "failed",
                reason="Task pass-rate decreases must remain within the limit",
                actual=regressions,
                limit=policy.max_regressed_tasks,
            )
        )
        for identifier in policy.critical_tasks:
            metrics = next(row.candidate for row in comparison.tasks if row.task_id == identifier)
            passed = (
                metrics is not None and metrics.passed == metrics.planned and metrics.planned > 0
            )
            checks.append(
                GateCheck(
                    name=f"critical.{identifier}",
                    status="passed" if passed else "failed",
                    reason="Every planned critical Task Trial must pass",
                )
            )
        checks.extend(_resource_checks(comparison, policy))
    statuses = {check.status for check in checks}
    status = next(
        (
            value
            for value in ("not_comparable", "insufficient_evidence", "failed")
            if value in statuses
        ),
        "passed",
    )
    return GateReport(status=status, policy=policy, checks=checks, comparison=comparison)
