"""Score saved execution facts without acquiring an Agent or changing evidence."""

import asyncio
from collections.abc import Mapping
from pathlib import Path
from uuid import uuid4

from xeval.domain.identity import content_fingerprint
from xeval.domain.observations import CapturedFrameStatus, ExecutionMetadata
from xeval.domain.results import AssessmentRecord
from xeval.domain.tasks import LLMGrader, Task
from xeval.evaluation.graders import evaluate_graders
from xeval.evaluation.model_client import EvaluationModel
from xeval.evaluation.observations import build_evaluation_record
from xeval.evaluation.policy import evaluation_verdict
from xeval.evaluation.runners import (
    CodeGraderRunner,
    GraderRunner,
    GradingContext,
    ModelGraderRunner,
)
from xeval.evaluation.template_engine import resolve_template
from xeval.storage.artifacts import ArtifactStore


async def assess_execution(
    directory: Path,
    evaluation_model: EvaluationModel | None = None,
    *,
    task: Task | None = None,
    runners: Mapping[str, GraderRunner] | None = None,
    skip: bool = False,
) -> AssessmentRecord:
    """Create an independent scoring attempt from an already persisted Trial.

    A replacement task changes graders only; all other captured task fields
    must remain unchanged. Code-only assessment needs no network or credentials. Each
    attempt retains its exact rubric and model identity. Unexpected errors are
    recorded and re-raised; cancellation preserves execution facts. With skip=True,
    persist observations with a skipped verdict without invoking any grader.
    """
    store = ArtifactStore(directory)
    execution = store.execution()
    captured_task = store.task()
    selected_task = task or captured_task
    if selected_task.model_dump(exclude={"graders"}) != captured_task.model_dump(
        exclude={"graders"}
    ):
        raise ValueError("Reassessment can replace graders only")
    evidence, events = store.evidence(), store.events()
    if (
        content_fingerprint(captured_task.model_dump(mode="json", exclude={"tags"}))
        != execution.task_fingerprint
    ):
        raise ValueError("Captured task does not match execution fingerprint")
    evidence_ids = {item.id for item in evidence}
    if any(event.evidence_id not in evidence_ids for event in events):
        raise ValueError("Normalized event references missing evidence")
    definitions = []
    for grader in selected_task.graders:
        definition = grader.model_dump(mode="json")
        if isinstance(grader, LLMGrader):
            definition["resolved_template"] = resolve_template(grader).snapshot()
        definitions.append(definition)
    assessment = AssessmentRecord(
        assessment_id=uuid4().hex,
        trial_id=execution.trial_id,
        grader_fingerprint=content_fingerprint(
            {
                "graders": definitions,
                "runners": {name: runner.version for name, runner in runners.items()}
                if runners is not None
                else {"code": CodeGraderRunner.version, "llm": ModelGraderRunner.version},
                "evaluation_model": evaluation_model.snapshot() if evaluation_model else None,
            }
        ),
        execution_fingerprint=content_fingerprint(
            {
                "execution": execution.model_dump(mode="json"),
                "evidence": [item.model_dump(mode="json") for item in evidence],
                "events": [item.model_dump(mode="json") for item in events],
            }
        ),
        status="error",
        evaluation_status="indeterminate",
    )
    destination = store.create_assessment(assessment.assessment_id)
    metadata: ExecutionMetadata = {
        "status": execution.execution_status,
        "capture_complete": execution.capture_complete,
        "terminal_observed": execution.terminal_observed,
        "termination_reason": execution.termination_reason,
        "stop_trigger": execution.stop_trigger,
        "attempted_turns": len(execution.turns),
        "planned_turns": execution.planned_turns,
    }

    implementations = (
        runners
        if runners is not None
        else {
            "code": CodeGraderRunner(),
            "llm": ModelGraderRunner(evaluation_model, destination.append_audit),
        }
    )
    try:
        record = build_evaluation_record(selected_task, events, metadata)
        destination.prepare(
            {
                "graders": definitions,
                "runner_versions": {
                    name: runner.version for name, runner in implementations.items()
                },
                "evaluation_model": evaluation_model.snapshot() if evaluation_model else None,
            },
            record,
        )
        if skip:
            assessment.status = "skipped"
            assessment.evaluation_status = "not_evaluated"
            return assessment
        context = GradingContext(
            record,
            tuple(
                CapturedFrameStatus(id=item.id, parse_error=item.parse_error) for item in evidence
            ),
            tuple(events),
            execution.capture_complete,
            execution.outcome,
        )
        grades, cancelled = await evaluate_graders(selected_task.graders, context, implementations)
        assessment.grades = grades
        assessment.status = "cancelled" if cancelled else "completed"
        assessment.evaluation_status = evaluation_verdict(execution.execution_status, grades)
    except asyncio.CancelledError:
        assessment.status = "cancelled"
        assessment.error = "Assessment cancelled"
    except Exception as error:
        assessment.error = f"Assessment failed ({type(error).__name__})"
        raise
    finally:
        destination.save(assessment)
    return assessment
