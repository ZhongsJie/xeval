"""Validate estimators against exhaustive finite-sample outcome selections."""

from itertools import combinations

import pytest

from xeval.evaluation.reliability import batch_reliability, estimate, task_reliability


def _trial(
    execution: str = "completed", evaluation: str = "passed", task: str = "one"
) -> dict[str, str]:
    """Build a minimal Trial record for aggregation and report fixtures."""
    return {
        "task_id": task,
        "assessment_status": "completed",
        "execution_status": execution,
        "evaluation_status": evaluation,
    }


def test_estimators_match_exhaustive_subsets():
    for n in range(1, 8):
        for c in range(n + 1):
            outcomes = [True] * c + [False] * (n - c)
            for k in range(1, n + 1):
                subsets = list(combinations(outcomes, k))
                values = estimate(n, c, k)
                assert values["pass_at_k"] == pytest.approx(sum(map(any, subsets)) / len(subsets))
                assert values["pass_pow_k"] == pytest.approx(sum(map(all, subsets)) / len(subsets))


def test_known_values_and_insufficient_samples():
    assert estimate(3, 2, 1) == pytest.approx({"pass_at_k": 2 / 3, "pass_pow_k": 2 / 3})
    assert estimate(3, 2, 2) == pytest.approx({"pass_at_k": 1, "pass_pow_k": 1 / 3})
    assert estimate(3, 2, 3) == {"pass_at_k": 1, "pass_pow_k": 0}
    assert estimate(3, 2, 4) == {"pass_at_k": None, "pass_pow_k": None}
    assert estimate(0, 0, 1) == {"pass_at_k": None, "pass_pow_k": None}


@pytest.mark.parametrize(
    "n,c,k", [(-1, 0, 1), (2, 3, 1), (1, -1, 1), (1, 1, 0), (True, 1, 1), (1, 1, 1.0)]
)
def test_estimate_rejects_invalid_counts(n, c, k):
    with pytest.raises(ValueError):
        estimate(n, c, k)


def test_errors_unknowns_and_unevaluated_remain_visible():
    trials = [
        _trial(),
        _trial(evaluation="failed"),
        _trial("error", "indeterminate"),
        _trial("cancelled", "passed"),
        _trial(evaluation="not_evaluated"),
        _trial(evaluation="indeterminate"),
        _trial("blocked", "failed"),
    ]
    metric = task_reliability(trials, 8)
    assert metric["started"] == 7 and metric["graded"] == 2 and metric["passed"] == 1
    first = metric["estimates"][0]
    assert first["all_started"]["pass_at_k"] == pytest.approx(1 / 7)
    assert first["graded_only"]["pass_at_k"] == pytest.approx(1 / 2)
    assert metric["estimates"][-1]["all_started"]["pass_at_k"] is None
    assert metric["execution"]["cancelled"] == 1
    assert metric["evaluation"]["indeterminate"] == 2


def test_tasks_are_not_weighted_by_number_of_trials_or_dropped_when_unstarted():
    metrics = batch_reliability(
        [_trial()] * 3 + [_trial(evaluation="failed", task="two")],
        [{"id": "queued", "planned_trials": 4}],
    )
    assert set(metrics) == {"one", "two", "queued"}
    assert metrics["one"]["started"] == 3
    assert metrics["two"]["passed"] == 0
    assert metrics["queued"]["estimates"][-1]["all_started"]["pass_at_k"] is None


@pytest.mark.parametrize("planned", [-1, True, 1.5])
def test_planned_count_validation(planned):
    with pytest.raises(ValueError):
        task_reliability([], planned)
