"""Export saved agent evaluation batches to Excel workbooks."""

import re
from collections.abc import Mapping
from io import BytesIO
from typing import Any

from xlsxwriter import Workbook

from xeval.application.report_views import BatchView, bucket, grader_aggregate
from xeval.domain.tasks import ConversationInput

_MAX_CELL_CHARS = 32_000
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def batch_excel_filename(batch_id: str) -> str:
    """Return a safe ASCII attachment filename derived from the batch ID."""
    cleaned = _SAFE_FILENAME_RE.sub("-", batch_id).strip(".-")
    return f"{cleaned}.xlsx" if cleaned else "batch-report.xlsx"


def _truncate_cell(text: str | None) -> str | None:
    """Bound inline cell text safely below Excel's 32,767-character cell limit."""
    if text is None or len(text) <= _MAX_CELL_CHARS:
        return text
    return text[: _MAX_CELL_CHARS - 1] + "\u2026"


def _format_grade_summary(grades: list[dict[str, Any]]) -> str:
    """Format a compact one-line summary of all recorded grades for a trial."""
    parts = []
    for grade in grades:
        label = f"{grade['grader_id']}: {bucket(grade)}"
        score = grade.get("score")
        threshold = grade.get("threshold")
        if score is not None and threshold is not None:
            label += f" ({score:.3g}/{threshold:.3g})"
        elif score is not None:
            label += f" ({score:.3g})"
        parts.append(label)
    return "; ".join(parts)


def _write_optional_percent(
    sheet: Any, row: int, col: int, value: float | None, percent_format: Any
) -> None:
    """Write a numeric percentage cell or leave blank when the metric is unknown."""
    if value is not None:
        sheet.write_number(row, col, value, percent_format)


def export_batch_excel(
    summary: dict[str, Any],
    trial_outputs: Mapping[str, tuple[str | None, str | None]] | None = None,
) -> bytes:
    """Build an Excel workbook for a validated saved agent evaluation batch.

    Args:
        summary: Validated batch summary dictionary.
        trial_outputs: Optional mapping from ``trial_id`` to
            ``(output_text, output_error)`` resolved from saved assessment
            artifacts. Missing entries leave output cells blank.

    Returns:
        Raw ``.xlsx`` workbook bytes with Summary, Tasks, Graders, Trials,
        Grades, and Outputs worksheets. All strings are written as literal text
        (no formula evaluation or URL auto-linking). Long outputs are split
        across consecutive rows in the Outputs sheet to fit Excel's cell limit.
    """
    view = BatchView(summary)
    outputs = trial_outputs or {}
    repeat = int(summary["experiment"]["repeat"])
    display_name = summary["experiment"]["identity"].get("identity") or summary["batch_id"]
    task_inputs = {
        task_id: ConversationInput.model_validate(plan["input"]).text
        for task_id, plan in view.plans.items()
    }
    grader_ids = sorted(
        {grade["grader_id"] for trial in summary["trials"] for grade in trial["grades"]}
    )
    ordered_trials = view.sorted_trials()

    buffer = BytesIO()
    with Workbook(buffer, {"strings_to_formulas": False, "strings_to_urls": False}) as workbook:
        header = workbook.add_format({"bold": True, "bg_color": "#E2E8F0"})
        percent = workbook.add_format({"num_format": "0.0%"})

        _write_summary_sheet(workbook, summary, view, display_name, header, percent)
        _write_tasks_sheet(workbook, view, task_inputs, repeat, header, percent)
        _write_graders_sheet(workbook, summary["trials"], grader_ids, header)
        _write_trials_sheet(workbook, view, ordered_trials, task_inputs, outputs, header)
        _write_grades_sheet(workbook, view, ordered_trials, header)
        _write_outputs_sheet(workbook, view, ordered_trials, outputs, header)

    return buffer.getvalue()


def _write_summary_sheet(
    workbook: Workbook,
    summary: dict[str, Any],
    view: BatchView,
    display_name: str,
    header: Any,
    percent: Any,
) -> None:
    """Write batch-level metadata, status counts, and token usage totals."""
    sheet = workbook.add_worksheet("Summary")
    sheet.set_column("A:A", 28)
    sheet.set_column("B:B", 44)
    sheet.write_row(0, 0, ["Metric", "Value"], header)

    execution = summary.get("execution", {})
    assessment = summary.get("assessment", {})
    evaluation = summary.get("evaluation", {})
    token_usage = summary.get("token_usage", {})
    eval_usage = summary.get("evaluation_model_token_usage", {})
    experiment = summary.get("experiment", {})

    rows: list[tuple[str, Any, bool]] = [
        ("Batch ID", summary["batch_id"], False),
        ("Display name", display_name, False),
        ("Operation", summary.get("operation"), False),
        ("Started at", summary.get("started_at"), False),
        ("Finished at", summary.get("finished_at"), False),
        ("Duration (s)", summary.get("duration"), False),
        ("Repeat", experiment.get("repeat"), False),
        ("Concurrency", experiment.get("concurrency"), False),
        ("Tasks", len(view.groups), False),
        ("Planned trials", summary.get("planned"), False),
        ("Started trials", summary.get("started"), False),
        ("Passed trials", summary.get("passed"), False),
        ("Pass rate", summary.get("pass_rate"), True),
        ("Execution completed", execution.get("completed", 0), False),
        ("Execution error", execution.get("error", 0), False),
        ("Execution blocked", execution.get("blocked", 0), False),
        ("Execution cancelled", execution.get("cancelled", 0), False),
        ("Assessment completed", assessment.get("completed", 0), False),
        ("Assessment error", assessment.get("error", 0), False),
        ("Assessment skipped", assessment.get("skipped", 0), False),
        ("Assessment cancelled", assessment.get("cancelled", 0), False),
        ("Evaluation passed", evaluation.get("passed", 0), False),
        ("Evaluation failed", evaluation.get("failed", 0), False),
        ("Evaluation indeterminate", evaluation.get("indeterminate", 0), False),
        ("Evaluation not evaluated", evaluation.get("not_evaluated", 0), False),
        ("Agent input tokens", token_usage.get("input_tokens"), False),
        ("Agent output tokens", token_usage.get("output_tokens"), False),
        ("Agent total tokens", token_usage.get("total_tokens"), False),
        ("Evaluation model input tokens", eval_usage.get("input_tokens"), False),
        ("Evaluation model output tokens", eval_usage.get("output_tokens"), False),
        ("Evaluation model total tokens", eval_usage.get("total_tokens"), False),
    ]
    for row_index, (label, value, is_percent) in enumerate(rows, 1):
        sheet.write(row_index, 0, label)
        if is_percent:
            _write_optional_percent(sheet, row_index, 1, value, percent)
        else:
            sheet.write(row_index, 1, value)
    sheet.freeze_panes(1, 0)


def _write_tasks_sheet(
    workbook: Workbook,
    view: BatchView,
    task_inputs: Mapping[str, str],
    repeat: int,
    header: Any,
    percent: Any,
) -> None:
    """Write one full-batch summary row per task, including reliability and means."""
    sheet = workbook.add_worksheet("Tasks")
    headers = [
        "Task ID",
        "Task name",
        "Tags",
        "Input",
        "Planned",
        "Started",
        "Passed",
        "Failed",
        "Indeterminate",
        "Not evaluated",
        "Execution errors",
        "Assessment errors",
        "Pass rate",
        "Unstable",
        "Reliability k",
        "pass@k",
        "pass^k",
        "Avg duration (s)",
        "Avg input tokens",
        "Avg output tokens",
        "Identity warning",
    ]
    sheet.set_column("A:B", 26)
    sheet.set_column("C:C", 20)
    sheet.set_column("D:D", 52)
    sheet.set_column("E:T", 16)
    sheet.set_column("U:U", 32)
    sheet.write_row(0, 0, headers, header)

    task_ids = list(view.groups)
    for row_index, task_id in enumerate(task_ids, 1):
        row = view.task_row(task_id, repeat)
        plan = view.plans.get(task_id, {})
        tags = ", ".join(plan.get("tags", []))
        started = row["started"]
        pass_rate = row["passed"] / started if started else None
        evaluation_counts = row["evaluation_counts"]
        execution_counts = row["execution_counts"]
        assessment_counts = row["assessment_counts"]
        reliability = row["reliability"]
        performance = row["performance"]

        sheet.write_row(
            row_index,
            0,
            [
                row["task_id"],
                row["task_name"],
                tags or None,
                _truncate_cell(task_inputs.get(task_id)),
                row["planned"],
                started,
                row["passed"],
                evaluation_counts.get("failed", 0),
                evaluation_counts.get("indeterminate", 0),
                evaluation_counts.get("not_evaluated", 0),
                execution_counts.get("error", 0),
                assessment_counts.get("error", 0),
            ],
        )
        _write_optional_percent(sheet, row_index, 12, pass_rate, percent)
        sheet.write(row_index, 13, row["unstable"])
        sheet.write(row_index, 14, reliability["k"])
        _write_optional_percent(sheet, row_index, 15, reliability["pass_at_k"], percent)
        _write_optional_percent(sheet, row_index, 16, reliability["pass_pow_k"], percent)
        sheet.write_row(
            row_index,
            17,
            [
                performance["duration"]["value"],
                performance["input_tokens"]["value"],
                performance["output_tokens"]["value"],
                row["identity_warning"],
            ],
        )
    sheet.freeze_panes(1, 0)
    sheet.autofilter(0, 0, len(task_ids), len(headers) - 1)


def _write_graders_sheet(
    workbook: Workbook,
    trials: list[dict[str, Any]],
    grader_ids: list[str],
    header: Any,
) -> None:
    """Write full-batch per-grader status counts, mean score, and assertion totals."""
    sheet = workbook.add_worksheet("Graders")
    headers = [
        "Grader ID",
        "Recorded",
        "Total trials",
        "Passed",
        "Failed",
        "Unknown",
        "Error",
        "Cancelled",
        "Not present",
        "Mean score",
        "Scored trials",
        "Assertions passed",
        "Assertions total",
    ]
    sheet.set_column("A:A", 30)
    sheet.set_column("B:M", 16)
    sheet.write_row(0, 0, headers, header)

    for row_index, grader_id in enumerate(grader_ids, 1):
        aggregate = grader_aggregate(trials, grader_id)
        counts = aggregate["counts"]
        sheet.write_row(
            row_index,
            0,
            [
                grader_id,
                aggregate["recorded_count"],
                aggregate["total_trials"],
                counts["passed"],
                counts["failed"],
                counts["unknown"],
                counts["error"],
                counts["cancelled"],
                counts["not_present"],
                aggregate["score"]["value"],
                aggregate["score"]["known"],
                aggregate["assertions_passed"],
                aggregate["assertions_total"],
            ],
        )
    sheet.freeze_panes(1, 0)
    sheet.autofilter(0, 0, len(grader_ids), len(headers) - 1)


def _write_trials_sheet(
    workbook: Workbook,
    view: BatchView,
    ordered_trials: list[dict[str, Any]],
    task_inputs: Mapping[str, str],
    outputs: Mapping[str, tuple[str | None, str | None]],
    header: Any,
) -> None:
    """Write one row per trial with execution, assessment, usage, and preview content."""
    sheet = workbook.add_worksheet("Trials")
    headers = [
        "Task ID",
        "Task name",
        "Trial ID",
        "Iteration",
        "Assessment ID",
        "Session ID",
        "Execution status",
        "Assessment status",
        "Evaluation status",
        "Termination reason",
        "Stop result",
        "Capture complete",
        "Duration (s)",
        "Input tokens",
        "Output tokens",
        "Total tokens",
        "Error",
        "Grades summary",
        "Input",
        "Final output",
        "Output error",
    ]
    sheet.set_column("A:C", 26)
    sheet.set_column("D:D", 10)
    sheet.set_column("E:F", 24)
    sheet.set_column("G:P", 16)
    sheet.set_column("Q:R", 34)
    sheet.set_column("S:T", 56)
    sheet.set_column("U:U", 30)
    sheet.write_row(0, 0, headers, header)

    for row_index, trial in enumerate(ordered_trials, 1):
        task_id = trial["task_id"]
        token_usage = trial.get("token_usage", {})
        output_text, output_error = outputs.get(trial["trial_id"], (None, None))
        sheet.write_row(
            row_index,
            0,
            [
                task_id,
                view.task_name(task_id),
                trial["trial_id"],
                trial["iteration"],
                trial["assessment_id"],
                trial.get("session_id"),
                trial["execution_status"],
                trial["assessment_status"],
                trial["evaluation_status"],
                trial.get("termination_reason"),
                trial.get("stop_result"),
                trial.get("capture_complete"),
                trial.get("duration"),
                token_usage.get("input_tokens"),
                token_usage.get("output_tokens"),
                token_usage.get("total_tokens"),
                _truncate_cell(trial.get("error")),
                _truncate_cell(_format_grade_summary(trial.get("grades", []))),
                _truncate_cell(task_inputs.get(task_id)),
                _truncate_cell(output_text),
                output_error,
            ],
        )
    sheet.freeze_panes(1, 0)
    sheet.autofilter(0, 0, len(ordered_trials), len(headers) - 1)


def _write_grades_sheet(
    workbook: Workbook,
    view: BatchView,
    ordered_trials: list[dict[str, Any]],
    header: Any,
) -> None:
    """Write one row per recorded grade across all trials."""
    sheet = workbook.add_worksheet("Grades")
    headers = [
        "Task ID",
        "Task name",
        "Trial ID",
        "Iteration",
        "Grader ID",
        "Grader type",
        "Status",
        "Issue",
        "Score",
        "Threshold",
        "Assertions passed",
        "Assertions total",
        "Duration (s)",
        "Reason",
        "Error",
    ]
    sheet.set_column("A:C", 24)
    sheet.set_column("D:D", 10)
    sheet.set_column("E:E", 26)
    sheet.set_column("F:M", 16)
    sheet.set_column("N:O", 48)
    sheet.write_row(0, 0, headers, header)

    row_index = 1
    for trial in ordered_trials:
        task_id = trial["task_id"]
        task_name = view.task_name(task_id)
        for grade in trial.get("grades", []):
            assertions = grade.get("assertions", [])
            sheet.write_row(
                row_index,
                0,
                [
                    task_id,
                    task_name,
                    trial["trial_id"],
                    trial["iteration"],
                    grade["grader_id"],
                    grade.get("grader_type"),
                    grade["status"],
                    grade.get("issue"),
                    grade.get("score"),
                    grade.get("threshold"),
                    sum(item["status"] == "passed" for item in assertions),
                    len(assertions),
                    grade.get("duration"),
                    _truncate_cell(grade.get("reason")),
                    _truncate_cell(grade.get("error")),
                ],
            )
            row_index += 1
    sheet.freeze_panes(1, 0)
    sheet.autofilter(0, 0, row_index - 1, len(headers) - 1)


def _write_outputs_sheet(
    workbook: Workbook,
    view: BatchView,
    ordered_trials: list[dict[str, Any]],
    outputs: Mapping[str, tuple[str | None, str | None]],
    header: Any,
) -> None:
    """Write complete trial outputs, splitting long responses across consecutive rows."""
    sheet = workbook.add_worksheet("Outputs")
    headers = ["Task ID", "Task name", "Trial ID", "Iteration", "Part", "Final output", "Error"]
    sheet.set_column("A:C", 24)
    sheet.set_column("D:E", 10)
    sheet.set_column("F:F", 72)
    sheet.set_column("G:G", 32)
    sheet.write_row(0, 0, headers, header)

    row_index = 1
    for trial in ordered_trials:
        task_id = trial["task_id"]
        task_name = view.task_name(task_id)
        output_text, output_error = outputs.get(trial["trial_id"], (None, None))
        if output_text:
            for part, offset in enumerate(range(0, len(output_text), _MAX_CELL_CHARS), 1):
                sheet.write_row(
                    row_index,
                    0,
                    [
                        task_id,
                        task_name,
                        trial["trial_id"],
                        trial["iteration"],
                        part,
                        output_text[offset : offset + _MAX_CELL_CHARS],
                        None,
                    ],
                )
                row_index += 1
        else:
            sheet.write_row(
                row_index,
                0,
                [
                    task_id,
                    task_name,
                    trial["trial_id"],
                    trial["iteration"],
                    1,
                    output_text,
                    output_error,
                ],
            )
            row_index += 1
    sheet.freeze_panes(1, 0)
    sheet.autofilter(0, 0, row_index - 1, len(headers) - 1)
