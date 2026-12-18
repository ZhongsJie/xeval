"""Project saved summary facts into bounded, filterable report workspaces."""

from collections import Counter
from math import isfinite
from typing import Any

from xeval.application.report_models import (
    CompactTrialRow,
    GradeFact,
    MetricMean,
    ReportFilters,
    TaskGraderCell,
    TaskReportRow,
    TrialGraderCell,
)
from xeval.evaluation.policy import trial_passed
from xeval.evaluation.reliability import estimate

BUCKETS = ("passed", "failed", "unknown", "error", "cancelled", "not_present")


def finite(value: Any) -> float | None:
    """Return a usable nonnegative observation without inventing zero."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        converted = float(value)
    except OverflowError:
        return None
    return converted if isfinite(converted) and converted >= 0 else None


def mean(values: list[Any], total: int) -> dict:
    """Return the known-value mean and explicit denominator coverage."""
    known = [number for value in values if (number := finite(value)) is not None]
    return MetricMean(
        value=sum(value / len(known) for value in known) if known else None,
        known=len(known),
        total=total,
    ).model_dump()


def bucket(grade: dict | None) -> str:
    """Classify recorded Grade issues without treating absence as failure."""
    if grade is None:
        return "not_present"
    if grade.get("issue") == "cancelled":
        return "cancelled"
    if grade.get("issue") == "grader_error" or grade.get("error"):
        return "error"
    return "unknown" if grade["status"] == "indeterminate" else grade["status"]


def counts(values: list[str]) -> dict[str, int]:
    """Return compact exact counts for one independent status dimension."""
    return dict(Counter(values))


def grade_cell(trial: dict, identifier: str) -> dict:
    """Project one exact Grader ID without exposing definitions or evidence."""
    grade = next((item for item in trial["grades"] if item["grader_id"] == identifier), None)
    assertions = grade.get("assertions", []) if grade else []
    cell = {
        "grader_id": identifier,
        "present": grade is not None,
        "bucket": bucket(grade),
        "status": grade["status"] if grade else None,
        "issue": grade.get("issue") if grade else None,
        "score": finite(grade.get("score")) if grade else None,
        "threshold": finite(grade.get("threshold")) if grade else None,
        "assertions_passed": sum(item["status"] == "passed" for item in assertions),
        "assertions_total": len(assertions),
    }

    return TrialGraderCell.model_validate(cell).model_dump(mode="json")


def grader_aggregate(trials: list[dict], identifier: str, conflict: bool = False) -> dict:
    """Aggregate only the selected Grader while retaining absent-record counts."""
    cells = [grade_cell(trial, identifier) for trial in trials]
    score = mean([cell["score"] for cell in cells], len(trials))
    if conflict:
        score["value"] = None
    cell = {
        "grader_id": identifier,
        "counts": {key: sum(cell["bucket"] == key for cell in cells) for key in BUCKETS},
        "score": score,
        "assertions_passed": sum(cell["assertions_passed"] for cell in cells),
        "assertions_total": sum(cell["assertions_total"] for cell in cells),
        "assertion_grades": sum(cell["assertions_total"] > 0 for cell in cells),
        "recorded_count": sum(cell["present"] for cell in cells),
        "total_trials": len(trials),
    }

    return TaskGraderCell.model_validate(cell).model_dump(mode="json")


def grade_fact(grade: dict) -> dict:
    """Return compact complete comparison facts for one recorded Grade."""
    reason = grade.get("reason") or grade.get("error") or ""
    fact = {
        key: grade.get(key) for key in ("grader_id", "status", "issue", "score", "threshold")
    } | {"reason_preview": reason[:160], "reason_truncated": len(reason) > 160}

    return GradeFact.model_validate(fact).model_dump(mode="json")


class BatchView:
    """An immutable per-request index over one validated saved summary.

    Full-Task statistics are computed before result filters. No method opens
    Trial artifacts, so global sorting does not trigger full-content loading.
    """

    def __init__(self, summary: dict, filters: ReportFilters | None = None) -> None:
        """Index declared and observed identities and reject duplicate facts."""
        self.summary = summary
        self.filters = filters or ReportFilters()
        self.filters.validate_combination()
        plans = summary["tasks"]
        self.plans = {task["id"]: task for task in plans}
        if len(self.plans) != len(plans):
            raise ValueError("Duplicate Task IDs")
        self.by_id = {trial["trial_id"]: trial for trial in summary["trials"]}
        if len(self.by_id) != len(summary["trials"]):
            raise ValueError("Duplicate Trial IDs")
        self.groups = {identifier: [] for identifier in self.plans}
        observed = sorted({trial["task_id"] for trial in summary["trials"]} - self.plans.keys())
        self.groups.update({identifier: [] for identifier in observed})
        for trial in summary["trials"]:
            identifiers = [grade["grader_id"] for grade in trial["grades"]]
            if len(identifiers) != len(set(identifiers)):
                raise ValueError("Duplicate Grader IDs")
            self.groups[trial["task_id"]].append(trial)
        self.rank = {identifier: index for index, identifier in enumerate(self.groups)}
        self.conflicts = {
            identifier: len(
                {
                    (
                        trial["task_fingerprint"],
                        trial["grader_fingerprint"],
                        trial["policy_version"],
                    )
                    for trial in trials
                }
            )
            > 1
            for identifier, trials in self.groups.items()
        }
        self.unstable = {
            identifier: {
                trial["evaluation_status"]
                for trial in trials
                if trial["execution_status"] == "completed"
                and trial["assessment_status"] == "completed"
            }
            >= {"passed", "failed"}
            for identifier, trials in self.groups.items()
        }

    def task_name(self, identifier: str) -> str:
        """Return a saved readable identity, falling back to the exact ID."""
        plan = self.plans.get(identifier, {})
        observed = next(
            (trial.get("task_name") for trial in self.groups[identifier] if trial.get("task_name")),
            None,
        )
        return plan.get("name") or observed or identifier

    def trial_matches(self, trial: dict) -> bool:
        """Apply every Trial condition to the same selected assessment result."""
        query = self.filters
        for name in ("execution", "assessment", "evaluation"):
            expected = getattr(query, name)
            if expected is not None and trial[name + "_status"] != expected:
                return False
        if query.assessment_error and not (
            trial["assessment_status"] == "error"
            or any(bucket(grade) == "error" for grade in trial["grades"])
        ):
            return False
        if query.grader_id:
            cell = grade_cell(trial, query.grader_id)
            if query.grader_status is not None:
                if cell["bucket"] != query.grader_status:
                    return False
            elif not cell["present"]:
                return False
            if query.score_min is not None and (
                cell["score"] is None or cell["score"] < query.score_min
            ):
                return False
            if query.score_max is not None and (
                cell["score"] is None or cell["score"] > query.score_max
            ):
                return False
        return True

    def matching_groups(self) -> list[str]:
        """Return Task membership before sorting without narrowing its metrics."""
        result = []
        for identifier, trials in self.groups.items():
            if self.filters.task_id and identifier != self.filters.task_id:
                continue
            if (
                self.filters.search.casefold()
                not in f"{identifier} {self.task_name(identifier)}".casefold()
            ):
                continue
            if (
                self.filters.unstable is not None
                and self.unstable[identifier] != self.filters.unstable
            ):
                continue
            if self.filters.has_trial_conditions and not any(
                self.trial_matches(trial) for trial in trials
            ):
                continue
            result.append(identifier)
        return result

    def _task_sort_value(self, identifier: str) -> float | None:
        """Select a full-group value for stable Task ordering."""
        query = self.filters
        trials = self.groups[identifier]
        if query.sort == "failed_count":
            return sum(trial["evaluation_status"] == "failed" for trial in trials)
        if query.sort == "score":
            return grader_aggregate(trials, query.grader_id, self.conflicts[identifier])["score"][
                "value"
            ]
        values = [
            trial.get("duration")
            if query.sort == "duration"
            else trial["token_usage"].get(query.sort)
            for trial in trials
        ]
        return mean(values, len(trials))["value"]

    def sorted_tasks(self) -> list[str]:
        """Sort the full matching Task set with unknown numeric values last."""
        identifiers = self.matching_groups()
        if self.filters.sort == "default":
            return identifiers
        reverse = (
            self.filters.direction or ("asc" if self.filters.sort == "score" else "desc")
        ) == "desc"
        values = {identifier: self._task_sort_value(identifier) for identifier in identifiers}
        known = [identifier for identifier in identifiers if values[identifier] is not None]
        known.sort(key=lambda identifier: values[identifier], reverse=reverse)
        return known + [identifier for identifier in identifiers if values[identifier] is None]

    def sorted_trials(self, identifier: str | None = None) -> list[dict]:
        """Sort matching Trials globally or within a Task using stable tie keys."""
        groups = [identifier] if identifier is not None else self.matching_groups()
        result = [
            trial for key in groups for trial in self.groups[key] if self.trial_matches(trial)
        ]
        result.sort(
            key=lambda trial: (self.rank[trial["task_id"]], trial["iteration"], trial["trial_id"])
        )
        query = self.filters
        if query.sort == "default":
            return result

        def value(trial: dict) -> float | None:
            """Select one numeric ordering dimension without converting unknowns."""
            if query.sort == "failed_count":
                return float(trial["evaluation_status"] == "failed")
            if query.sort == "score":
                return grade_cell(trial, query.grader_id)["score"]
            return finite(
                trial.get("duration")
                if query.sort == "duration"
                else trial["token_usage"].get(query.sort)
            )

        known = [trial for trial in result if value(trial) is not None]
        unknown = [trial for trial in result if value(trial) is None]
        reverse = (query.direction or ("asc" if query.sort == "score" else "desc")) == "desc"
        known.sort(key=value, reverse=reverse)
        return known + unknown

    def task_row(self, identifier: str, k: int) -> dict:
        """Project a full-group Task aggregate for one selected k."""
        trials = self.groups[identifier]
        total = len(trials)
        passed = sum(trial_passed(trial) for trial in trials)
        planned = self.plans.get(identifier, {}).get("planned_trials", total)
        performance = {"duration": mean([trial.get("duration") for trial in trials], total)}
        performance.update(
            {
                name: mean([trial["token_usage"].get(name) for trial in trials], total)
                for name in ("input_tokens", "output_tokens")
            }
        )
        row = TaskReportRow(
            task_id=identifier,
            task_name=self.task_name(identifier),
            planned=planned,
            started=total,
            passed=passed,
            execution_counts=counts([trial["execution_status"] for trial in trials]),
            assessment_counts=counts([trial["assessment_status"] for trial in trials]),
            evaluation_counts=counts([trial["evaluation_status"] for trial in trials]),
            unstable=self.unstable[identifier],
            matching_trials=sum(self.trial_matches(trial) for trial in trials),
            performance=performance,
            reliability={
                "k": k,
                "n": total,
                "planned": planned,
                "passed": passed,
                "scope": "all_started",
                **estimate(total, passed, k),
                "insufficient_samples": total < k,
            },
            identity_warning="Inconsistent saved Task or scoring identity"
            if self.conflicts[identifier]
            else None,
            selected_grader_score=grader_aggregate(
                trials, self.filters.grader_id, self.conflicts[identifier]
            )["score"]
            if self.filters.grader_id
            else None,
            grader_cells=[
                grader_aggregate(trials, grader_id, self.conflicts[identifier])
                for grader_id in self.filters.grader_columns
            ],
        )
        return row.model_dump(mode="json")

    def trial_row(self, trial: dict) -> dict:
        """Project a compact single-Trial row without opening content files."""
        entries = [grade_fact(grade) for grade in trial["grades"]]
        priorities = {"error": 0, "failed": 1, "unknown": 2, "cancelled": 3, "passed": 4}
        entries.sort(
            key=lambda grade: (
                grade["grader_id"] != self.filters.grader_id,
                priorities.get(
                    bucket(
                        next(
                            item
                            for item in trial["grades"]
                            if item["grader_id"] == grade["grader_id"]
                        )
                    ),
                    5,
                ),
            )
        )
        reason = next((grade["reason_preview"] for grade in entries if grade["reason_preview"]), "")
        result = {
            key: trial.get(key)
            for key in (
                "trial_id",
                "task_id",
                "task_name",
                "iteration",
                "assessment_id",
                "session_id",
                "execution_status",
                "assessment_status",
                "evaluation_status",
                "task_fingerprint",
                "grader_fingerprint",
                "policy_version",
            )
        } | {
            "duration": finite(trial.get("duration")),
            "token_usage": {
                name: finite(trial["token_usage"].get(name))
                for name in ("input_tokens", "output_tokens", "total_tokens")
            },
            "identity_warning": "Inconsistent saved Task or scoring identity"
            if self.conflicts[trial["task_id"]]
            else None,
            "score_summary": {
                "counts": counts([bucket(grade) for grade in trial["grades"]]),
                "total": len(entries),
                "entries": entries[:2],
                "reason_preview": reason,
            },
            "grader_cells": [
                grade_cell(trial, identifier) for identifier in self.filters.grader_columns
            ],
        }
        return CompactTrialRow.model_validate(result).model_dump(mode="json")
