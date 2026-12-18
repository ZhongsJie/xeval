"""Compute batch metrics once for CLI, reports and future regression gates."""

from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from xeval.domain.results import TrialResult
from xeval.domain.tasks import BatchOptions, Task
from xeval.evaluation.policy import trial_passed
from xeval.evaluation.reliability import batch_reliability
from xeval.evaluation.usage import aggregate_usage


def summarize_batch(
    batch_id: str,
    directory: Path,
    tasks: Sequence[Task],
    results: Sequence[TrialResult],
    options: BatchOptions,
    started_at: str,
    finished_at: str,
    duration: float,
) -> dict:
    """Return metrics without opening files, acquiring resources or rendering HTML."""
    passed = sum(trial_passed(result.model_dump(mode="json")) for result in results)
    summary = {
        "schema_version": 1,
        "operation": "run",
        "batch_id": batch_id,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration": duration,
        "directory": str(directory),
        "planned": len(tasks) * options.repeat,
        "concurrency": options.concurrency,
        "started": len(results),
        "passed": passed,
        "pass_rate": passed / len(results) if results else None,
        "execution": dict(Counter(result.execution_status for result in results)),
        "evaluation": dict(Counter(result.evaluation_status for result in results)),
        "assessment": dict(Counter(result.assessment_status for result in results)),
        "trials": [result.model_dump(mode="json") for result in results],
        "tasks": [
            {
                "id": task.id,
                "name": task.name,
                "tags": task.tags,
                "input": task.input.model_dump(mode="json"),
                "planned_trials": options.repeat,
            }
            for task in tasks
        ],
    }
    summary["task_reliability"] = batch_reliability(summary["trials"], summary["tasks"])
    summary["token_usage"] = aggregate_usage(summary["trials"])
    summary["task_token_usage"] = {
        task.id: aggregate_usage(
            [trial for trial in summary["trials"] if trial["task_id"] == task.id]
        )
        for task in tasks
    }
    model_usage_records = []
    for trial in summary["trials"]:
        for grade in trial["grades"]:
            if grade["grader_type"] == "llm":
                model_usage_records.append({"token_usage": grade.get("evaluation_model_usage")})
    summary["evaluation_model_token_usage"] = aggregate_usage(model_usage_records)
    return summary
