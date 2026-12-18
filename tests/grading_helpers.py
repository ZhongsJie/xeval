"""Construct grader contexts for model and rule behavior tests."""

from collections.abc import Callable, Sequence

from xeval.domain.events import Event, Evidence
from xeval.domain.observations import CapturedFrameStatus, ExecutionMetadata
from xeval.domain.results import Grade, Outcome
from xeval.domain.tasks import Task
from xeval.evaluation.graders import evaluate_graders
from xeval.evaluation.model_client import EvaluationModel
from xeval.evaluation.observations import build_evaluation_record
from xeval.evaluation.runners import CodeGraderRunner, GradingContext, ModelGraderRunner


async def grade_task(
    task: Task,
    evidence: Sequence[Evidence],
    events: Sequence[Event],
    complete: bool,
    metadata: ExecutionMetadata,
    model: EvaluationModel | None,
    audit: Callable[[dict], None],
) -> tuple[list[Grade], bool]:
    """Exercise production runners over an explicitly assembled captured view."""
    context = GradingContext(
        build_evaluation_record(task, events, metadata),
        tuple(CapturedFrameStatus(id=item.id, parse_error=item.parse_error) for item in evidence),
        tuple(events),
        complete,
        Outcome(),
    )
    return await evaluate_graders(
        task.graders, context, {"code": CodeGraderRunner(), "llm": ModelGraderRunner(model, audit)}
    )
