"""Run concrete graders through one interface over read-only observations."""

import asyncio
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from time import monotonic
from typing import Protocol

from xeval.domain.events import Event
from xeval.domain.observations import CapturedFrameStatus, EvaluationRecord
from xeval.domain.results import Grade, Outcome
from xeval.domain.tasks import Grader, GraderDefinition, LLMGrader
from xeval.evaluation.assertions import evaluate
from xeval.evaluation.model_client import EvaluationModel, ModelEvaluationError
from xeval.evaluation.template_engine import (
    InsufficientObservationsError,
    prepare_evaluation,
    resolve_template,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GradingContext:
    """A captured input view shared by deterministic and model-based runners."""

    record: EvaluationRecord
    capture: Sequence[CapturedFrameStatus]
    events: Sequence[Event]
    complete: bool
    outcome: Outcome


class GraderRunner(Protocol):
    """Evaluate one configured dimension without driving the target Agent."""

    version: str

    async def run(self, grader: GraderDefinition, context: GradingContext) -> Grade:
        """Return evidence-based scoring or an explicit unavailable verdict."""
        ...


class CodeGraderRunner:
    """Evaluate canonical assertions with explicit evidence integrity."""

    version = "code-v2"

    async def run(self, grader: GraderDefinition, context: GradingContext) -> Grade:
        """Score all configured assertions, retaining unknowns in the denominator."""
        if not isinstance(grader, Grader):
            raise TypeError("Code runner requires a code grader")
        checks = [
            evaluate(rule, context.capture, context.events, context.complete)
            for rule in grader.assertions
        ]
        if any(check.status == "failed" for check in checks):
            status = "failed"
        elif any(check.status == "indeterminate" for check in checks):
            status = "indeterminate"
        else:
            status = "passed"
        return Grade(
            grader_id=grader.id,
            status=status,
            score=sum(check.status == "passed" for check in checks) / len(checks),
            assertions=checks,
            issue="insufficient_evidence" if status == "indeterminate" else None,
        )


class ModelGraderRunner:
    """Own model request preparation, audit and provider failure classification."""

    version = "model-v1"

    def __init__(
        self, evaluation_model: EvaluationModel | None, audit: Callable[[dict], None]
    ) -> None:
        """Use caller-owned model resources and an independently persisted audit."""
        self.evaluation_model = evaluation_model
        self.audit = audit

    async def run(self, grader: GraderDefinition, context: GradingContext) -> Grade:
        """Assess one rubric without converting provider errors to Agent failures."""
        if not isinstance(grader, LLMGrader):
            raise TypeError("Model runner requires a model grader")
        grade = Grade(
            grader_id=grader.id,
            grader_type="llm",
            status="indeterminate",
            threshold=grader.threshold,
            evaluator=grader.evaluator,
            template=resolve_template(grader).snapshot(),
        )
        started = monotonic()
        grade.model = (
            self.evaluation_model.snapshot().get("model") if self.evaluation_model else None
        )
        model_assessment = None
        raw_output = None
        try:
            if self.evaluation_model is None:
                raise ModelEvaluationError("LLM grader requires an independent evaluation model")
            request = prepare_evaluation(grader, context.record)
        except (ModelEvaluationError, InsufficientObservationsError) as error:
            logger.warning("Grader preparation unavailable grader=%s", grader.id, exc_info=True)
            grade.reason = grade.error = str(error)
            grade.issue = (
                "insufficient_evidence"
                if isinstance(error, InsufficientObservationsError)
                else "grader_error"
            )
        else:
            self.audit(
                {
                    "grader_id": grader.id,
                    "status": "requested",
                    "grader": grader.model_dump(mode="json"),
                    "evaluation_model": self.evaluation_model.snapshot(),
                    "observations": request.observations,
                    "template": request.template,
                    "messages": [
                        {"role": "system", "content": request.system_prompt},
                        {"role": "user", "content": request.user_prompt},
                    ],
                }
            )
            try:
                model_assessment = await self.evaluation_model.assess(request)
            except asyncio.CancelledError:
                logger.warning("Evaluation model grading cancelled grader=%s", grader.id)
                grade.issue = "cancelled"
                grade.reason = grade.error = "Evaluation model grading cancelled"
            except ModelEvaluationError as error:
                logger.warning(
                    "Evaluation model request failed grader=%s", grader.id, exc_info=True
                )
                grade.reason = grade.error = str(error)
                grade.issue = "grader_error"
                raw_output = error.raw_output
                grade.evaluation_model_usage = error.token_usage
            if model_assessment:
                grade.score, grade.reason = (
                    model_assessment.verdict.score,
                    model_assessment.verdict.reason,
                )
                grade.model, grade.duration, grade.evaluation_model_usage = (
                    model_assessment.model,
                    model_assessment.duration,
                    model_assessment.token_usage,
                )
                if model_assessment.verdict.status == "unknown":
                    grade.issue = "insufficient_evidence"
                if model_assessment.verdict.status == "scored":
                    grade.status = "passed" if grade.score >= grader.threshold else "failed"
        grade.duration = monotonic() - started
        self.audit(
            {
                "grader_id": grader.id,
                "status": "completed",
                "grade": grade.model_dump(mode="json"),
                "raw_output": model_assessment.raw_output if model_assessment else raw_output,
            }
        )
        logger.info(
            "Grader finished grader=%s status=%s score=%s duration=%.3fs",
            grader.id,
            grade.status,
            grade.score,
            monotonic() - started,
        )
        return grade
