"""Read validated local batches and policies for offline regression reporting."""

from collections import Counter
from pathlib import Path

import yaml

from xeval.application.queries import read_summary
from xeval.config.errors import ConfigurationError
from xeval.domain.regression import BatchSnapshot, GatePolicy
from xeval.evaluation.policy import trial_passed
from xeval.storage.artifacts import write_json


def load_batch(source: Path) -> BatchSnapshot:
    """Reject inconsistent counts and identities before trusting saved metrics."""
    value = read_summary(source)
    try:
        batch = BatchSnapshot.model_validate(
            {
                **{key: value[key] for key in BatchSnapshot.model_fields if key != "tasks"},
                "tasks": [
                    {key: task.get(key) for key in ("id", "name", "planned_trials")}
                    for task in value["tasks"]
                ],
            }
        )
    except ValueError as error:
        raise ConfigurationError(
            "Invalid batch summary: inconsistent plans or Trial identities"
        ) from error
    passed = sum(trial_passed(trial.model_dump()) for trial in batch.trials)
    if passed != batch.passed:
        raise ConfigurationError("Invalid batch summary: passed count differs")
    rate = passed / batch.started if batch.started else None
    if value["pass_rate"] != rate:
        raise ConfigurationError("Invalid batch summary: pass rate differs")
    for field in ("execution", "assessment", "evaluation"):
        actual = Counter(getattr(trial, f"{field}_status") for trial in batch.trials)
        if actual != Counter(value[field]):
            raise ConfigurationError(f"Invalid batch summary: {field} distribution differs")
    for trial in batch.trials:
        identifiers = [grade.grader_id for grade in trial.grades]
        if len(identifiers) != len(set(identifiers)):
            raise ConfigurationError("Invalid batch summary: duplicate Grader IDs")
    return batch


def load_gate_policy(path: Path) -> GatePolicy:
    """Load strict declarative thresholds; never evaluate configuration as code."""
    try:
        return GatePolicy.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise ConfigurationError(f"Invalid gate policy: {path}") from error


def save_report(output: Path | None, report: dict, sources: list[Path]) -> None:
    """Atomically save a report outside source artifacts and policy inputs.

    An explicit output may create its parent directory. Source summaries,
    their entire batch directories, and policy files remain read-only.
    """
    if output is None:
        return
    target = output.resolve()
    for source in sources:
        resolved = source.resolve()
        if resolved.is_dir():
            protected = resolved
        elif resolved.name == "summary.json":
            protected = resolved.parent
        else:
            protected = resolved
        if target == protected or target.is_relative_to(protected):
            raise ConfigurationError("Report output must be outside source artifacts and policy")
    output.parent.mkdir(parents=True, exist_ok=True)
    write_json(output, report)
