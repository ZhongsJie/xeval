"""Dispatch graders independently of execution, persistence and overall policy."""

import asyncio
import logging
from collections.abc import Mapping, Sequence

from xeval.domain.results import Grade
from xeval.domain.tasks import GraderDefinition
from xeval.evaluation.runners import GraderRunner, GradingContext

logger = logging.getLogger(__name__)


async def evaluate_graders(
    graders: Sequence[GraderDefinition],
    context: GradingContext,
    runners: Mapping[str, GraderRunner],
) -> tuple[list[Grade], bool]:
    """Run selected implementations; cancellation retains all previous grades.

    Runner errors propagate to the assessment owner. Provider failures and
    insufficient observations are classified by their runner. This module never
    acquires an Agent, reads files, projects observations or changes execution.
    """
    grades = []
    cancelled = context.record.execution.status == "cancelled"
    for grader in graders:
        logger.info("Grader started grader=%s type=%s", grader.id, grader.type)
        if cancelled and grader.type == "llm":
            grade = Grade(
                grader_id=grader.id,
                grader_type=grader.type,
                status="indeterminate",
                issue="cancelled",
                reason="Grading cancelled before this grader started",
                error="Grading cancelled",
            )
        else:
            try:
                grade = await runners[grader.type].run(grader, context)
            except asyncio.CancelledError:
                grade = Grade(
                    grader_id=grader.id,
                    grader_type=grader.type,
                    status="indeterminate",
                    issue="cancelled",
                    reason="Grader cancelled",
                )
        grade.grader_version = runners[grader.type].version
        cancelled = cancelled or grade.issue == "cancelled"
        grades.append(grade)
        logger.info(
            "Grader finished grader=%s status=%s score=%s", grader.id, grade.status, grade.score
        )
    return grades, cancelled
