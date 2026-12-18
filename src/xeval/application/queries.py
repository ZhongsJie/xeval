"""Query persisted batches and bounded evidence without modifying their sources."""

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from xeval.application.model_eval_report import (
    export_model_eval_excel,
    read_model_eval_report,
    summarize_model_eval,
)
from xeval.application.report_excel import batch_excel_filename, export_batch_excel
from xeval.application.report_models import (
    BatchSummary,
    GradePreview,
    ReportFilters,
    RowContentPreview,
    SavedEvaluationRecord,
    ScoringConfiguration,
    TrialContentPreview,
    TrialFilters,
    TrialNavigation,
)
from xeval.application.report_views import BatchView, grade_fact, grader_aggregate
from xeval.config.errors import ConfigurationError
from xeval.domain.tasks import ConversationInput, Task
from xeval.evaluation.reliability import batch_reliability
from xeval.storage.artifacts import read_json_object


def page(items: list, offset: int = 0, limit: int = 50) -> dict:
    """Return a bounded page; reject invalid pagination instead of clamping it."""
    if offset < 0 or not 1 <= limit <= 200:
        raise ValueError("offset must be nonnegative and limit must be between 1 and 200")
    return {
        "items": items[offset : offset + limit],
        "total": len(items),
        "offset": offset,
        "limit": limit,
    }


def read_summary(source: Path) -> dict:
    """Validate one current-format summary without executing or rendering anything."""
    path = source / "summary.json" if source.is_dir() else source
    try:
        return BatchSummary.model_validate(read_json_object(path)).model_dump(mode="json")
    except ValueError as error:
        raise ConfigurationError("Invalid batch summary") from error


class ModelEvalReportQuery:
    """Page a selected model evaluation snapshot and export the full workbook."""

    def __init__(self, source: Path) -> None:
        """Read and validate the saved model evaluation once."""
        self.source = source.resolve()
        self._report = read_model_eval_report(self.source)
        self._overall, self._tasks, self._inputs = summarize_model_eval(self._report)
        self._input_records = {
            (record.task_id, record.input_id): record for record in self._report.input_records
        }
        variable_columns: list[str] = []
        seen_columns: set[str] = set()
        for record in self._report.input_records:
            for key in record.variables:
                if key not in seen_columns:
                    seen_columns.add(key)
                    variable_columns.append(key)
        self._variable_columns = variable_columns

    def _started_at(self) -> datetime:
        """Resolve the reported time or recover it from an older artifact."""
        if self._report.started_at is not None:
            return self._report.started_at.astimezone(UTC)
        directory_timestamp = self.source.parent.name.rsplit("-", 1)[0]
        try:
            return datetime.strptime(directory_timestamp, "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=UTC)
        except ValueError:
            return datetime.fromtimestamp(self.source.stat().st_mtime, tz=UTC)

    def catalog_entry(self, report: str) -> dict:
        """Describe a model evaluation for the workspace report picker."""
        return {
            "report": report,
            "filename": self.source.name,
            "task_id": self._report.task_id,
            "dataset_id": self._report.dataset_id,
            "started_at": self._started_at().isoformat(timespec="microseconds"),
            "pass_rate": self._overall["pass_rate"],
        }

    def view(
        self,
        offset: int = 0,
        limit: int = 50,
        search: str = "",
        column: str = "all",
        *,
        status: str = "",
        task_id: str = "",
        input_id: str = "",
    ) -> dict:
        """Return compact summaries and paged trials without large body or output payloads."""
        columns = {
            "task",
            "input",
            "label",
            "attempt",
            "status",
            "expected_tool",
            "tool_calls",
            "error",
            "duration",
            "output",
        }
        variable_column = column[4:] if column.startswith("var:") else None
        if (
            column != "all"
            and column not in columns
            and (variable_column is None or variable_column not in self._variable_columns)
        ):
            raise ValueError("Unknown model trial search column")
        if status not in {"", "passed", "failed", "error"}:
            raise ValueError("Unknown model trial status")
        needle = search.strip().casefold()
        matches = []
        for trial in self._report.trials:
            trial_task_id = trial.task_id or self._report.task_id
            if task_id and trial_task_id != task_id:
                continue
            if input_id and trial.input_id != input_id:
                continue
            if status and trial.status != status:
                continue
            if needle:
                record = self._input_records.get((trial_task_id, trial.input_id))
                variables = record.variables if record is not None else {}
                values = {
                    "task": trial_task_id,
                    "input": "\n".join((trial.input_id, trial.input_text or "")),
                    "label": trial.input_label or "",
                    "attempt": str(trial.attempt),
                    "status": trial.status,
                    "expected_tool": trial.expected_tool,
                    "tool_calls": ", ".join(trial.tool_calls),
                    "error": trial.error or "",
                    "duration": ""
                    if trial.duration_seconds is None
                    else f"{trial.duration_seconds:.3f}",
                }
                for key, raw_value in variables.items():
                    values[f"var:{key}"] = (
                        raw_value
                        if isinstance(raw_value, str)
                        else json.dumps(raw_value, ensure_ascii=False)
                    )
                if column == "output":
                    values["output"] = (
                        json.dumps(trial.output, ensure_ascii=False)
                        if trial.output is not None
                        else ""
                    )
                fields = values.values() if column == "all" else (values.get(column, ""),)
                if not any(needle in value.casefold() for value in fields):
                    continue
            matches.append(trial)
        trials = page(matches, offset, limit)
        compact_items = []
        for trial in trials["items"]:
            trial_task_id = trial.task_id or self._report.task_id
            record = self._input_records.get((trial_task_id, trial.input_id))
            compact_items.append(
                {
                    **trial.model_dump(mode="json", exclude={"output"}),
                    "task_id": trial_task_id,
                    "variables": record.variables if record is not None else {},
                    "has_request_body": record is not None and record.request_body is not None,
                    "has_output": trial.output is not None,
                }
            )
        trials["items"] = compact_items
        return {
            **self._report.model_dump(mode="json", exclude={"trials", "input_records"}),
            "variable_columns": self._variable_columns,
            "overall": self._overall,
            "tasks": self._tasks,
            "inputs": self._inputs,
            "trials": trials,
        }

    def detail(self, task_id: str, input_id: str, *, attempt: int | None = None) -> dict:
        """Load the deduplicated request body and optional trial output on demand."""
        record = self._input_records.get((task_id, input_id))
        matching_trials = [
            trial
            for trial in self._report.trials
            if (trial.task_id or self._report.task_id) == task_id and trial.input_id == input_id
        ]
        if record is None and not matching_trials:
            raise FileNotFoundError("Model evaluation input not found")
        selected_trial = None
        if attempt is not None:
            selected_trial = next(
                (trial for trial in matching_trials if trial.attempt == attempt), None
            )
            if selected_trial is None:
                raise FileNotFoundError("Model evaluation trial not found")
        first = matching_trials[0] if matching_trials else None
        return {
            "task_id": task_id,
            "input_id": input_id,
            "input_label": record.input_label
            if record is not None
            else (first.input_label if first is not None else None),
            "expected_tool": record.expected_tool
            if record is not None
            else (first.expected_tool if first is not None else ""),
            "variables": record.variables if record is not None else {},
            "request_body": record.request_body if record is not None else None,
            "trial": {
                **selected_trial.model_dump(mode="json"),
                "task_id": selected_trial.task_id or self._report.task_id,
            }
            if selected_trial is not None
            else None,
        }

    def excel(self) -> bytes:
        """Return the workbook containing all recorded trials."""
        return export_model_eval_excel(self._report)


class ReportQuery:
    """Own read-only report resolution within one explicit real directory.

    All artifact paths, including regrade references and symlinks, must resolve
    within this root. No directory or missing artifact is created by reads.
    """

    def __init__(self, source: Path) -> None:
        """Bind a root; a missing root represents an empty viewer until created."""
        self.root = source.resolve()
        if self.root.exists() and not self.root.is_dir():
            raise ValueError("Report source must be a directory")

    def _path(self, relative: str) -> Path:
        """Resolve a supported artifact path and reject escapes from the root."""
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root):
            raise PermissionError("Artifact is outside the selected report source")
        return path

    def model_eval(self, report: str) -> ModelEvalReportQuery:
        """Read an explicitly selected model report within the source."""
        path = self._path(report)
        if path.suffix.lower() != ".json" or not path.is_file():
            raise FileNotFoundError("Model evaluation report not found")
        return ModelEvalReportQuery(path)

    def model_evals(self, selected: ModelEvalReportQuery | None = None) -> list[dict]:
        """Discover model reports in descending order of execution time."""
        entries = [selected.catalog_entry("@selected")] if selected is not None else []
        excluded = selected.source if selected is not None else None
        for directory, children, filenames in os.walk(self.root):
            if "summary.json" in filenames:
                children.clear()
            for filename in filenames:
                path = Path(directory) / filename
                if path.suffix.lower() != ".json" or path.is_symlink() or path == excluded:
                    continue
                key = path.relative_to(self.root).as_posix()
                try:
                    entries.append(self.model_eval(key).catalog_entry(key))
                except (OSError, ValueError):
                    continue
        entries.sort(key=lambda entry: entry["report"])
        entries.sort(key=lambda entry: entry["started_at"], reverse=True)
        return entries

    def summary(self, batch: str) -> dict:
        """Return a validated batch, addressed by its source-relative directory."""
        return read_summary(self._path(str(Path(batch) / "summary.json")))

    def reports(self) -> dict:
        """Discover complete summaries, preserving safe warnings for broken files."""
        reports, warnings = [], []
        for path in sorted(self.root.rglob("summary.json")):
            key = path.parent.relative_to(self.root).as_posix()
            try:
                summary = self.summary(key)
                reports.append(
                    {
                        **{
                            name: value
                            for name, value in summary.items()
                            if name not in {"trials", "tasks", "experiment"}
                        },
                        "source_relative_path": key,
                        "display_name": summary["experiment"]["identity"].get("identity")
                        or summary["batch_id"],
                        "summary_path": str(path),
                    }
                )
            except (OSError, ValueError, TypeError, KeyError) as error:
                warnings.append({"source_relative_path": key, "error": type(error).__name__})
        reports.sort(key=lambda item: item["source_relative_path"])
        reports.sort(key=lambda item: item["started_at"] or "", reverse=True)
        return {"reports": reports, "warnings": warnings}

    def trials(
        self,
        batch: str,
        search: str = "",
        execution: str = "",
        evaluation: str = "",
        offset: int = 0,
        limit: int = 50,
    ) -> dict:
        """Page bounded content and scoring, retaining full-batch Task reliability.

        Only selected output records are opened, never raw evidence or templates.
        An unavailable output affects that row's preview, not the whole page.
        Reliability uses every started Trial before filtering or pagination.
        """
        page([], offset, limit)
        filters = TrialFilters(
            search=search, execution=execution or None, evaluation=evaluation or None
        )
        summary = self.summary(batch)
        selected = [
            trial
            for trial in summary["trials"]
            if filters.search.casefold()
            in f"{trial['task_id']} {trial.get('task_name') or ''}".casefold()
            and (filters.execution is None or trial["execution_status"] == filters.execution)
            and (filters.evaluation is None or trial["evaluation_status"] == filters.evaluation)
        ]
        result = page(selected, offset, limit)
        plans = {task["id"]: task for task in summary["tasks"]}
        items = []
        for trial in result["items"]:
            plan = plans.get(trial["task_id"])
            input_text = (
                ConversationInput.model_validate(plan["input"]).text
                if plan is not None
                else "Task input unavailable"
            )
            preview = self._content_preview(batch, trial, input_text)
            items.append(
                {
                    **{
                        key: value for key, value in trial.items() if key not in {"grades", "turns"}
                    },
                    **preview.model_dump(mode="json"),
                }
            )
        reliability = batch_reliability(summary["trials"], summary["tasks"])
        visible_tasks = {trial["task_id"] for trial in items}
        return {
            **result,
            "items": items,
            "task_reliability": {
                key: value for key, value in reliability.items() if key in visible_tasks
            },
        }

    def _content_preview(self, batch: str, trial: dict, input_text: str) -> TrialContentPreview:
        """Read one selected output and isolate unavailable or escaped artifacts."""
        scoring = []
        for grade in trial["grades"]:
            reason = grade["reason"] or grade["error"]
            if not reason:
                for assertion in grade["assertions"]:
                    if assertion["status"] != "passed":
                        reason = assertion["reason"]
                        break
            scoring.append(
                GradePreview(
                    grader_id=grade["grader_id"],
                    status=grade["status"],
                    score=grade["score"],
                    threshold=grade["threshold"],
                    reason=reason[:400] if reason else None,
                    assertions_passed=sum(
                        assertion["status"] == "passed" for assertion in grade["assertions"]
                    ),
                    assertions_total=len(grade["assertions"]),
                )
            )
        preview = TrialContentPreview(
            input=input_text[:800], input_truncated=len(input_text) > 800, scoring=scoring
        )
        try:
            directory = self._directory(batch, trial)
            assessment = Path("assessments") / trial["assessment_id"] / "evaluation_record.json"
            record = SavedEvaluationRecord.model_validate(
                read_json_object(self._artifact(directory, str(assessment)))
            )
            preview.output = record.output[:800]
            preview.output_truncated = len(record.output) > 800
        except PermissionError:
            preview.output_error = "Final output is outside the selected source."
        except (OSError, ValueError, TypeError, KeyError):
            preview.output_error = "Saved final output is unavailable."
        return preview

    def _directory(self, batch: str, trial: dict) -> Path:
        """Resolve a known Trial without rereading its batch summary."""
        for key in ("trial_id", "assessment_id"):
            value = trial[key]
            if not value or Path(value).name != value or value in {".", ".."}:
                raise PermissionError("Invalid artifact identifier")
        relative = trial["artifact_path"] or trial["trial_id"]
        return self._path(str(Path(batch) / relative))

    def _trial(self, batch: str, identifier: str) -> tuple[dict, Path]:
        """Locate a selected result and its bounded execution artifact directory."""
        for trial in self.summary(batch)["trials"]:
            if trial["trial_id"] == identifier:
                return trial, self._directory(batch, trial)
        raise FileNotFoundError("Trial not found")

    def _artifact(self, directory: Path, name: str) -> Path:
        """Check individual files too, preventing file-level symlink escapes."""
        return self._path(str((directory / name).relative_to(self.root)))

    def detail(self, batch: str, identifier: str) -> dict:
        """Read public Task and selected scoring output for one Trial on demand."""
        trial, directory = self._trial(batch, identifier)
        snapshot = read_json_object(self._artifact(directory, "config.json"))
        task = Task.model_validate(snapshot["task"])
        if task.id != trial["task_id"]:
            raise ValueError("Captured Task does not match the selected Trial")
        assessment = Path("assessments") / trial["assessment_id"] / "evaluation_record.json"
        record = SavedEvaluationRecord.model_validate(
            read_json_object(self._artifact(directory, str(assessment)))
        )
        configuration = ScoringConfiguration.model_validate(
            read_json_object(self._artifact(directory, str(assessment.parent / "config.json")))
        )
        return {
            "result": trial,
            "task": task.model_dump(mode="json"),
            "output": record.output,
            "graders": configuration.graders,
        }

    def compact_summary(
        self, batch: str, summary: dict | None = None, grader_columns: list[str] | None = None
    ) -> dict:
        """Return public Batch identity and counters without bodies or paths."""
        saved = summary if summary is not None else self.summary(batch)
        view = BatchView(saved)
        names = (
            "batch_id",
            "operation",
            "started_at",
            "finished_at",
            "duration",
            "planned",
            "started",
            "passed",
            "pass_rate",
            "execution",
            "assessment",
            "evaluation",
            "token_usage",
            "evaluation_model_token_usage",
        )
        return {name: saved.get(name) for name in names} | {
            "source_relative_path": batch,
            "available_grader_ids": [
                identifier
                for identifier in (grader_columns or [])
                if any(
                    grade["grader_id"] == identifier
                    for trial in saved["trials"]
                    for grade in trial["grades"]
                )
            ],
            "task_count": len(view.groups),
            "experiment": {
                "identity": saved["experiment"]["identity"],
                "repeat": saved["experiment"]["repeat"],
                **{
                    name: saved["experiment"].get(name)
                    for name in (
                        "fingerprint_version",
                        "task_fingerprints",
                        "scoring_fingerprint",
                        "policy_version",
                        "tools_fingerprint",
                        "connection_fingerprint",
                        "concurrency",
                    )
                },
            },
            "display_name": saved["experiment"]["identity"].get("identity") or saved["batch_id"],
        }

    def compact_reports(self, search: str = "", offset: int = 0, limit: int = 50) -> dict:
        """Search complete Batch discovery and omit private legacy metadata."""
        page([], offset, limit)
        discovered = self.reports()
        names = (
            "batch_id",
            "source_relative_path",
            "display_name",
            "operation",
            "started_at",
            "finished_at",
            "duration",
            "planned",
            "started",
            "passed",
            "pass_rate",
            "execution",
            "assessment",
            "evaluation",
        )
        reports = [{name: item.get(name) for name in names} for item in discovered["reports"]]
        selected = [
            item
            for item in reports
            if search.casefold()
            in " ".join(
                str(item.get(name) or "")
                for name in ("batch_id", "display_name", "source_relative_path", "started_at")
            ).casefold()
        ]
        return page(selected, offset, limit) | {"warnings": discovered["warnings"]}

    def tasks(
        self,
        batch: str,
        filters: ReportFilters | None = None,
        offset: int = 0,
        limit: int = 50,
        k: int | None = None,
        locate_trial: str = "",
        include_previews: bool = False,
    ) -> dict:
        """Page full-Task metrics, optionally previewing the first matching Trial.

        Preview reads occur only after pagination and retain the selected
        assessment. The explicit Trial identity prevents an output being
        mistaken for a Task aggregate. Default compact reads open no artifacts.
        """
        page([], offset, limit)
        if type(include_previews) is not bool:
            raise ValueError("Invalid preview selection")
        saved = self.summary(batch)
        view = BatchView(saved, filters)
        selected = view.sorted_tasks()
        k = saved["experiment"]["repeat"] if k is None else k
        if type(k) is not int or not 1 <= k <= 2147483647:
            raise ValueError("Invalid reliability k")
        location = {}
        if locate_trial:
            if locate_trial not in view.by_id:
                raise FileNotFoundError("Trial not found")
            identifier = view.by_id[locate_trial]["task_id"]
            found = identifier in selected
            if found:
                offset = selected.index(identifier) // limit * limit
            location = {
                "located_task_id": identifier,
                "location": "found" if found else "filtered_out",
            }
        result = page(selected, offset, limit)
        result["items"] = [view.task_row(identifier, k) for identifier in result["items"]]
        if include_previews:
            for row in result["items"]:
                matching = view.sorted_trials(row["task_id"])
                row["preview"] = self._row_preview(
                    batch, view, row["task_id"], matching[0] if matching else None
                )
        return result | {
            "task_total": len(view.groups),
            "matched_tasks": len(selected),
            "matched_trials": sum(
                sum(view.trial_matches(trial) for trial in view.groups[identifier])
                for identifier in selected
            ),
            "scope": "batch_task_metrics",
            **location,
        }

    def task_input(self, batch: str, task_id: str) -> dict:
        """Read one configured Task input, including Tasks with no started Trial.

        Only the validated saved plan is projected; no Trial, output, template
        or evidence artifacts are opened. Unknown planned identities fail.
        """
        view = BatchView(self.summary(batch))
        plan = view.plans.get(task_id)
        if plan is None:
            raise FileNotFoundError("Task input not found")
        return {
            "task": {"id": plan["id"], "name": plan.get("name"), "input": plan["input"]},
            "input_error": None,
        }

    def compact_trials(
        self,
        batch: str,
        filters: ReportFilters | None = None,
        offset: int = 0,
        limit: int = 50,
        include_previews: bool = False,
    ) -> dict:
        """Page Trial facts; open selected outputs only for opt-in previews."""
        page([], offset, limit)
        if type(include_previews) is not bool:
            raise ValueError("Invalid preview selection")
        view = BatchView(self.summary(batch), filters)
        selected = view.sorted_trials()
        result = page(selected, offset, limit)
        result["items"] = [view.trial_row(trial) for trial in result["items"]]
        if include_previews:
            for row in result["items"]:
                row["preview"] = self._row_preview(
                    batch, view, row["task_id"], view.by_id[row["trial_id"]]
                )
        return result | {"matched_trials": len(selected), "scope": "matching_trials"}

    def _row_preview(self, batch: str, view: BatchView, task_id: str, trial: dict | None) -> dict:
        """Project bounded saved input/output, isolating one unavailable output."""
        plan = view.plans.get(task_id)
        input_text = ConversationInput.model_validate(plan["input"]).text if plan else None
        preview = RowContentPreview(
            trial_id=trial["trial_id"] if trial else None,
            iteration=trial["iteration"] if trial else None,
            session_id=trial.get("session_id") if trial else None,
            input=input_text[:800] if input_text is not None else None,
            input_truncated=input_text is not None and len(input_text) > 800,
            input_error="Saved Task input is unavailable." if input_text is None else None,
            output_state="not_started" if trial is None else "unavailable",
        )
        if trial is not None:
            content = self._content_preview(batch, trial, input_text or "")
            preview.output = content.output
            preview.output_truncated = content.output_truncated
            preview.output_error = content.output_error
            if content.output_error is None:
                preview.output_state = "available" if content.output else "empty"
        return preview.model_dump(mode="json")

    def analysis(
        self, batch: str, section: str, offset: int = 0, limit: int = 50, search: str = ""
    ) -> dict:
        """Return full-Batch health or recorded-Grader distributions."""
        page([], offset, limit)
        saved = self.summary(batch)
        view = BatchView(saved)
        if section == "overview":
            failures = sorted(
                view.groups,
                key=lambda identifier: (
                    -sum(
                        trial["evaluation_status"] == "failed" for trial in view.groups[identifier]
                    )
                ),
            )
            top = [
                {
                    "task_id": identifier,
                    "task_name": view.task_name(identifier),
                    "failed": sum(
                        trial["evaluation_status"] == "failed" for trial in view.groups[identifier]
                    ),
                    "started": len(view.groups[identifier]),
                }
                for identifier in failures[:5]
            ]
            return self.compact_summary(batch, saved) | {
                "scope": "full_batch",
                "top_failed_tasks": top,
            }
        if section != "scoring":
            raise ValueError("Invalid analysis section")
        identifiers = sorted(
            {grade["grader_id"] for trial in saved["trials"] for grade in trial["grades"]}
        )
        selected = [
            identifier for identifier in identifiers if search.casefold() in identifier.casefold()
        ]
        result = page(selected, offset, limit)
        result["items"] = [
            grader_aggregate(saved["trials"], identifier) for identifier in result["items"]
        ]
        return result | {
            "scope": "full_batch",
            "total_trials": len(saved["trials"]),
            "recorded_graders": len(identifiers),
        }

    def navigation(
        self,
        batch: str,
        identifier: str,
        filters: ReportFilters | None = None,
        mode: str = "tasks",
        task_limit: int = 50,
        trial_limit: int = 50,
        child_limit: int = 50,
    ) -> dict:
        """Resolve adjacent matching Trials and exact parent/child page offsets."""
        for size in (task_limit, trial_limit, child_limit):
            page([], 0, size)
        if mode not in {"tasks", "trials"}:
            raise ValueError("Invalid navigation mode")
        view = BatchView(self.summary(batch), filters)
        if identifier not in view.by_id:
            raise FileNotFoundError("Trial not found")
        task_ids = view.sorted_tasks()
        global_trials = view.sorted_trials()
        selected = (
            [trial for task_id in task_ids for trial in view.sorted_trials(task_id)]
            if mode == "tasks"
            else global_trials
        )
        ids = [trial["trial_id"] for trial in selected]
        result = {
            "previous_trial_id": None,
            "next_trial_id": None,
            "previous_location": None,
            "next_location": None,
            "position": None,
            "total": len(ids),
            "task_id": view.by_id[identifier]["task_id"],
            "selected_in_scope": identifier in ids,
        }
        if identifier not in ids:
            return TrialNavigation.model_validate(result).model_dump(mode="json")
        index = ids.index(identifier)
        result["position"] = index + 1
        for prefix, target in (("previous", index - 1), ("next", index + 1)):
            if not 0 <= target < len(ids):
                continue
            trial = selected[target]
            task_id = trial["task_id"]
            child_ids = [item["trial_id"] for item in view.sorted_trials(task_id)]
            result[prefix + "_trial_id"] = trial["trial_id"]
            result[prefix + "_location"] = {
                "task_id": task_id,
                "task_offset": task_ids.index(task_id) // task_limit * task_limit,
                "trial_offset": next(
                    number
                    for number, item in enumerate(global_trials)
                    if item["trial_id"] == trial["trial_id"]
                )
                // trial_limit
                * trial_limit,
                "child_offset": child_ids.index(trial["trial_id"]) // child_limit * child_limit,
            }
        return TrialNavigation.model_validate(result).model_dump(mode="json")

    def content(self, batch: str, identifier: str) -> dict:
        """Read selected content with independent safe input/output failures."""
        view = BatchView(self.summary(batch))
        if identifier not in view.by_id:
            raise FileNotFoundError("Trial not found")
        trial = view.by_id[identifier]
        result = view.trial_row(trial)
        result["grades"] = [grade_fact(grade) for grade in trial["grades"]]
        result.update(
            {
                name: trial.get(name)
                for name in (
                    "termination_reason",
                    "stop_result",
                    "capture_complete",
                    "planned_turns",
                    "turns",
                )
            }
        )
        response = {
            "result": result,
            "grades": result["grades"],
            "configured_turns": None,
            "task": None,
            "input_error": None,
            "output": None,
            "output_state": "unavailable",
            "output_error": None,
        }
        try:
            directory = self._directory(batch, trial)
        except (OSError, ValueError, TypeError):
            response["input_error"] = "Saved input is unavailable."
            response["output_error"] = "Saved final output is unavailable."
            return response
        try:
            task = Task.model_validate(
                read_json_object(self._artifact(directory, "config.json"))["task"]
            )
            if task.id != trial["task_id"]:
                raise ValueError("Saved Task identity mismatch")
            response["task"] = {
                "id": task.id,
                "name": task.name,
                "tags": task.tags,
                "input": task.input.model_dump(mode="json"),
            }
            response["configured_turns"] = response["task"]["input"]["turns"]
        except (OSError, ValueError, TypeError, KeyError):
            response["input_error"] = "Saved input is unavailable."
        try:
            assessment = Path("assessments") / trial["assessment_id"] / "evaluation_record.json"
            record = SavedEvaluationRecord.model_validate(
                read_json_object(self._artifact(directory, str(assessment)))
            )
            response["output"] = record.output
            response["output_state"] = "available" if record.output else "empty"
        except (OSError, ValueError, TypeError, KeyError):
            response["output_error"] = "Saved final output is unavailable."
        return response

    def records(
        self,
        batch: str,
        identifier: str,
        kind: str,
        offset: int = 0,
        limit: int = 50,
        reference: str = "",
        event_kind: str = "",
        turn_index: int | None = None,
        evidence_id: str = "",
    ) -> dict:
        """Stream a filtered JSONL page, keeping diagnostic and source positions.

        Evidence references retain the legacy starting-record offset. Event
        references locate a containing page and match canonical evidence IDs.
        No more than one page of decoded records is retained in memory.
        """
        page([], offset, limit)
        kinds = {
            "message",
            "reasoning",
            "tool_call",
            "tool_result",
            "interaction",
            "error",
            "end",
            "plan",
            "handoff",
        }
        if kind not in {"events", "evidence"} or (event_kind and event_kind not in kinds):
            raise ValueError("Invalid record kind")
        if turn_index is not None and (type(turn_index) is not int or turn_index < 1):
            raise ValueError("Invalid turn index")
        filters = bool(event_kind or turn_index is not None or evidence_id)
        if filters and (kind != "events" or reference):
            raise ValueError("Incompatible record controls")
        _, directory = self._trial(batch, identifier)
        path = self._artifact(directory, kind + ".jsonl")

        def records() -> Iterator[dict]:
            """Yield only matching semantic records plus undecodable diagnostics."""
            with path.open(encoding="utf-8") as stream:
                for number, line in enumerate(stream, 1):
                    if not line.strip():
                        continue
                    try:
                        value = json.loads(line)
                        if not isinstance(value, dict):
                            raise ValueError("Expected object")
                    except ValueError:
                        yield {"line": number, "data": None, "error": "Invalid JSON record"}
                        continue
                    if event_kind and value.get("kind") != event_kind:
                        continue
                    if turn_index is not None and value.get("turn_index") != turn_index:
                        continue
                    if evidence_id and value.get("evidence_id") != evidence_id:
                        continue
                    yield {"line": number, "data": value, "error": None}

        selected_line = None
        if reference:
            found = False
            for index, item in enumerate(records()):
                value = item["data"] or {}
                matches = value.get("id") == reference
                if kind == "events":
                    matches = (
                        matches
                        or value.get("evidence_id") == reference
                        or value.get("event_id") == reference
                    )
                if matches:
                    offset = index if kind == "evidence" else index // limit * limit
                    selected_line = item["line"]
                    found = True
                    break
            if not found:
                raise FileNotFoundError("Evidence reference not found")
        items, total, diagnostics = [], 0, 0
        for item in records():
            diagnostics += item["error"] is not None
            if offset <= total < offset + limit:
                items.append(item)
            total += 1
        result = {"items": items, "total": total, "offset": offset, "limit": limit}
        if filters or reference:
            result.update({"diagnostic_count": diagnostics, "selected_line": selected_line})
        return result

    def _trial_output(self, batch: str, trial: dict) -> tuple[str | None, str | None]:
        """Read one saved final output, isolating missing or out-of-root artifacts."""
        try:
            directory = self._directory(batch, trial)
            assessment = Path("assessments") / trial["assessment_id"] / "evaluation_record.json"
            record = SavedEvaluationRecord.model_validate(
                read_json_object(self._artifact(directory, str(assessment)))
            )
            return record.output, None
        except PermissionError:
            return None, "Final output is outside the selected source."
        except (OSError, ValueError, TypeError, KeyError):
            return None, "Saved final output is unavailable."

    def batch_excel(self, batch: str) -> tuple[bytes, str]:
        """Export a saved agent evaluation batch as an Excel workbook and filename."""
        saved = self.summary(batch)
        outputs = {trial["trial_id"]: self._trial_output(batch, trial) for trial in saved["trials"]}
        return export_batch_excel(saved, outputs), batch_excel_filename(saved["batch_id"])


def report_source(summary: dict) -> Path:
    """Choose a viewer root containing both a report and its execution artifacts.

    Regrades can live beside or beneath their original source, or under an
    explicit output directory. Resolve their references before choosing the
    common ancestor; do not weaken the viewer's artifact boundary checks.
    """
    directory = Path(summary["directory"]).resolve()
    paths = [directory.parent]
    if summary.get("operation") == "regrade":
        paths.extend(
            (directory / (trial["artifact_path"] or trial["trial_id"])).resolve()
            for trial in summary["trials"]
        )
        if summary.get("source"):
            paths.append((directory / summary["source"]).resolve())
    return Path(os.path.commonpath(paths))
