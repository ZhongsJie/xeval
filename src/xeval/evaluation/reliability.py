"""Estimate repeated-task success without pooling unrelated trial batches."""

from collections import Counter, defaultdict
from collections.abc import Sequence
from math import comb

from xeval.evaluation.policy import trial_passed


def estimate(n: int, c: int, k: int) -> dict[str, float | None]:
    """Estimate at-least-one and all-success probabilities from n trials.

    Uses sampling without replacement: 1-C(n-c,k)/C(n,k) and C(c,k)/C(n,k).
    Returns null values for insufficient samples; never extrapolates from c/n.

    Raises:
        ValueError: If counts are not integers with 0<=c<=n and k>=1.
    """
    if any(type(value) is not int for value in (n, c, k)) or not 0 <= c <= n or k < 1:
        raise ValueError("require integer counts with 0 <= c <= n and k >= 1")
    if n < k:
        return {"pass_at_k": None, "pass_pow_k": None}
    denominator = comb(n, k)
    return {
        "pass_at_k": 1 - comb(n - c, k) / denominator,
        "pass_pow_k": comb(c, k) / denominator,
    }


def task_reliability(trials: Sequence[dict], planned: int) -> dict:
    """Return counts and estimates for every k in one task's execution scope.

    Success requires completed execution and passed grading. Primary estimates
    include every started trial; graded estimates include only completed trials
    with a definitive passed/failed grade. Unstarted attempts are not samples.
    Execution and grading counts expose excluded/inconclusive records separately.

    Raises:
        ValueError: If planned is not a nonnegative integer.
    """
    if type(planned) is not int or planned < 0:
        raise ValueError("planned must be a nonnegative integer")
    n = len(trials)
    c = sum(trial_passed(trial) for trial in trials)
    graded = sum(
        trial["execution_status"] == "completed"
        and trial["assessment_status"] == "completed"
        and trial["evaluation_status"] in {"passed", "failed"}
        for trial in trials
    )
    return {
        "planned": planned,
        "started": n,
        "passed": c,
        "graded": graded,
        "execution": dict(Counter(trial["execution_status"] for trial in trials)),
        "evaluation": dict(Counter(trial["evaluation_status"] for trial in trials)),
        "estimates": [
            {"k": k, "all_started": estimate(n, c, k), "graded_only": estimate(graded, c, k)}
            for k in range(1, max(n, planned, 1) + 1)
        ],
    }


def batch_reliability(trials: Sequence[dict], tasks: Sequence[dict]) -> dict[str, dict]:
    """Compute each task independently within one batch, including unstarted tasks.

    Task declarations supply planned counts; missing declarations use observed
    counts. Call separately for each batch to avoid pooling configuration changes.
    """
    grouped = defaultdict(list)
    plans = {task["id"]: task.get("planned_trials", 0) for task in tasks}
    for task_id in plans:
        grouped[task_id] = []
    for trial in trials:
        grouped[trial["task_id"]].append(trial)
    return {
        task_id: task_reliability(items, plans.get(task_id, len(items)))
        for task_id, items in grouped.items()
    }


def macro_reliability(metrics: dict[str, dict], k: int) -> dict[str, dict]:
    """Average eligible tasks equally while retaining the full task denominator."""
    values = {"all_started": [], "graded_only": []}
    for metric in metrics.values():
        for scope, count in (("all_started", metric["started"]), ("graded_only", metric["graded"])):
            estimated = estimate(count, metric["passed"], k)
            if estimated["pass_at_k"] is not None:
                values[scope].append(estimated)
    result = {}
    for scope, estimates in values.items():
        count = len(estimates)
        result[scope] = {
            "eligible": count,
            "total": len(metrics),
            "pass_at_k": sum(value["pass_at_k"] for value in estimates) / count if count else None,
            "pass_pow_k": sum(value["pass_pow_k"] for value in estimates) / count
            if count
            else None,
        }
    return result
