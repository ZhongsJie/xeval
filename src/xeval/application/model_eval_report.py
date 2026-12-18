"""Summarize saved model evaluations and export Excel workbooks."""

import json
from collections import Counter
from io import BytesIO
from math import ceil
from pathlib import Path
from typing import TypedDict

from pydantic import JsonValue
from xlsxwriter import Workbook

from xeval.application.model_eval import ModelEvalReport, ModelEvalTrial


class ModelEvalStatistics(TypedDict):
    """Counts and pass rate across all attempts, including errors."""

    total: int
    passed: int
    failed: int
    errors: int
    pass_rate: float
    timed: int
    average_seconds: float | None
    p95_seconds: float | None


class TaskStatistics(ModelEvalStatistics):
    """Statistics for all trials belonging to one task."""

    task_id: str


class InputStatistics(TaskStatistics):
    """Statistics for one dataset input within a task."""

    input_id: str
    input_label: str | None
    input_text: str | None
    expected_tool: str
    variables: dict[str, JsonValue]
    has_request_body: bool


def _statistics(trials: list[ModelEvalTrial]) -> ModelEvalStatistics:
    """Summarize outcomes and nearest-rank p95 over measured trials only."""
    counts = Counter(trial.status for trial in trials)
    durations = sorted(
        trial.duration_seconds for trial in trials if trial.duration_seconds is not None
    )
    total = len(trials)
    return {
        "total": total,
        "passed": counts["passed"],
        "failed": counts["failed"],
        "errors": counts["error"],
        "pass_rate": counts["passed"] / total if total else 0.0,
        "timed": len(durations),
        "average_seconds": sum(durations) / len(durations) if durations else None,
        "p95_seconds": durations[ceil(0.95 * len(durations)) - 1] if durations else None,
    }


def summarize_model_eval(
    report: ModelEvalReport,
) -> tuple[ModelEvalStatistics, list[TaskStatistics], list[InputStatistics]]:
    """Compute batch-wide, per-task, and per-input statistics in report order."""
    by_task: dict[str, list[ModelEvalTrial]] = {}
    by_input: dict[tuple[str, str, str], list[ModelEvalTrial]] = {}
    for trial in report.trials:
        task_id = trial.task_id or report.task_id
        by_task.setdefault(task_id, []).append(trial)
        by_input.setdefault((task_id, trial.input_id, trial.expected_tool), []).append(trial)
    records_by_key = {(record.task_id, record.input_id): record for record in report.input_records}
    tasks = [
        TaskStatistics(task_id=task_id, **_statistics(trials))
        for task_id, trials in by_task.items()
    ]
    inputs = [
        InputStatistics(
            task_id=task_id,
            input_id=input_id,
            input_label=trials[0].input_label,
            input_text=trials[0].input_text,
            expected_tool=expected,
            variables=records_by_key[(task_id, input_id)].variables
            if (task_id, input_id) in records_by_key
            else {},
            has_request_body=(
                records_by_key[(task_id, input_id)].request_body is not None
                if (task_id, input_id) in records_by_key
                else False
            ),
            **_statistics(trials),
        )
        for (task_id, input_id, expected), trials in by_input.items()
    ]
    return _statistics(report.trials), tasks, inputs


def read_model_eval_report(path: Path) -> ModelEvalReport:
    """Read a saved JSON report and validate its trial records."""
    return ModelEvalReport.model_validate_json(path.read_bytes())


def export_model_eval_excel(report: ModelEvalReport) -> bytes:
    """Build a workbook with summary, input statistics, trials and original outputs.

    Responses are split across consecutive rows to fit Excel's cell size limit.
    Model-provided strings are written as text.
    """
    overall, by_task, by_input = summarize_model_eval(report)
    buffer = BytesIO()
    with Workbook(buffer, {"strings_to_formulas": False, "strings_to_urls": False}) as workbook:
        header = workbook.add_format({"bold": True, "bg_color": "#E2E8F0"})
        percent = workbook.add_format({"num_format": "0.0%"})
        summary = workbook.add_worksheet("Summary")
        inputs = workbook.add_worksheet("Inputs")
        tasks = workbook.add_worksheet("Tasks")
        trials = workbook.add_worksheet("Trials")
        responses = workbook.add_worksheet("Responses")
        summary.set_column("A:A", 22)
        summary.set_column("B:B", 36)
        summary.write_row(0, 0, ["Metric", "Value"], header)
        for row, (label, value) in enumerate(
            [
                ("Task", report.task_id),
                ("Dataset", report.dataset_id),
                ("Output type", report.output_type),
                ("Check", report.check),
                ("Repeat", report.repeat),
                ("Concurrency", report.concurrency),
                ("Total", overall["total"]),
                ("Passed", overall["passed"]),
                ("Failed", overall["failed"]),
                ("Errors", overall["errors"]),
            ],
            1,
        ):
            summary.write_row(row, 0, [label, value])
        summary.write(11, 0, "Pass rate")
        summary.write_number(11, 1, overall["pass_rate"], percent)

        summary.write_row(12, 0, ["Duration (s)", report.duration_seconds])
        summary.write_row(13, 0, ["Average trial (s)", overall["average_seconds"]])
        summary.write_row(14, 0, ["P95 trial (s)", overall["p95_seconds"]])
        summary.write_row(15, 0, ["Timed trials", overall["timed"]])

        labels = [
            "Total",
            "Passed",
            "Failed",
            "Errors",
            "Pass rate",
            "Average (s)",
            "P95 (s)",
            "Timed",
        ]
        for sheet, items, identifiers in (
            (tasks, by_task, [("task_id", "Task")]),
            (
                inputs,
                by_input,
                [
                    ("task_id", "Task"),
                    ("input_text", "Input"),
                    ("input_id", "Input ID"),
                    ("input_label", "Label"),
                    ("expected_tool", "Expected tool"),
                ],
            ),
        ):
            offset = len(identifiers)
            sheet.set_column(0, offset - 1, 24)
            if sheet is inputs:
                sheet.set_column("B:B", 60)
            sheet.write_row(0, 0, [label for _, label in identifiers] + labels, header)
            for row, item in enumerate(items, 1):
                sheet.write_row(
                    row,
                    0,
                    [
                        item["input_id"] if key == "input_text" and item[key] is None else item[key]
                        for key, _ in identifiers
                    ]
                    + [
                        item["total"],
                        item["passed"],
                        item["failed"],
                        item["errors"],
                    ],
                )
                sheet.write_number(row, offset + 4, item["pass_rate"], percent)
                sheet.write_row(
                    row, offset + 5, [item["average_seconds"], item["p95_seconds"], item["timed"]]
                )
            sheet.freeze_panes(1, 0)
            sheet.autofilter(0, 0, len(items), offset + len(labels) - 1)

        trials.set_column("A:C", 24)
        trials.set_column("B:B", 60)
        trials.set_column("F:I", 24)
        trials.write_row(
            0,
            0,
            [
                "Task",
                "Input",
                "Label",
                "Attempt",
                "Status",
                "Expected tool",
                "Tool calls",
                "Error",
                "Duration (s)",
                "Input ID",
            ],
            header,
        )
        responses.set_column("A:B", 24)
        responses.set_column("E:E", 72)
        responses.write_row(0, 0, ["Task", "Input", "Attempt", "Part", "Response JSON"], header)
        response_row = 1
        for row, trial in enumerate(report.trials, 1):
            trials.write_row(
                row,
                0,
                [
                    trial.task_id or report.task_id,
                    trial.input_text if trial.input_text is not None else trial.input_id,
                    trial.input_label,
                    trial.attempt,
                    trial.status,
                    trial.expected_tool,
                    ", ".join(trial.tool_calls),
                    trial.error,
                    trial.duration_seconds,
                    trial.input_id,
                ],
            )
            if trial.output is not None:
                raw = json.dumps(trial.output, ensure_ascii=True)
                for part, offset in enumerate(range(0, len(raw), 32_000), 1):
                    responses.write_row(
                        response_row,
                        0,
                        [
                            trial.task_id or report.task_id,
                            trial.input_id,
                            trial.attempt,
                            part,
                            raw[offset : offset + 32_000],
                        ],
                    )
                    response_row += 1

        for worksheet, rows, last_col in (
            (trials, len(report.trials), 9),
            (responses, response_row - 1, 4),
        ):
            worksheet.freeze_panes(1, 0)
            worksheet.autofilter(0, 0, rows, last_col)
    return buffer.getvalue()
