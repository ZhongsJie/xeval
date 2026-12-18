"""Define shared, versioned scoring and success policies without rendering."""

from collections.abc import Sequence

from xeval.domain.results import (
    AssessmentRecord,
    EvaluationStatus,
    ExecutionRecord,
    Grade,
    TrialResult,
)

POLICY_VERSION = "all-graders-v1"


def evaluation_verdict(execution_status: str, grades: Sequence[Grade]) -> EvaluationStatus:
    """Require every grader and healthy execution; retain fail-first semantics."""
    if not grades:
        return "not_evaluated"
    if any(grade.status == "failed" for grade in grades):
        return "failed"
    if execution_status != "completed" or any(grade.status == "indeterminate" for grade in grades):
        return "indeterminate"
    return "passed"


def trial_passed(trial: dict) -> bool:
    """Count only completed execution with a completed, passing assessment."""
    return (
        trial["execution_status"] == "completed"
        and trial["assessment_status"] == "completed"
        and trial["evaluation_status"] == "passed"
    )


def task_verdict(trials: Sequence[dict], planned: int) -> str:
    """Require all planned Trials to pass; keep unstarted tasks distinct."""
    if not trials:
        return "not-started"
    if len(trials) == planned and all(trial_passed(trial) for trial in trials):
        return "passed"
    return "not-passed"


def project_trial(execution: ExecutionRecord, assessment: AssessmentRecord) -> TrialResult:
    """Join matching records for presentation without changing either source."""
    if execution.trial_id != assessment.trial_id:
        raise ValueError("Assessment references a different Trial")
    return TrialResult(
        **execution.model_dump(),
        assessment_id=assessment.assessment_id,
        grader_fingerprint=assessment.grader_fingerprint,
        policy_version=assessment.policy_version,
        assessment_status=assessment.status,
        evaluation_status=assessment.evaluation_status,
        grades=assessment.grades,
    )


def comparison_key(trial: dict) -> str:
    """Keep changed task definitions and scoring configurations in separate groups.

    This is a grouping identity, not proof of controlled target or environment
    equivalence. Unknown target versions still prevent causal quality claims.
    """
    return ":".join(
        (
            trial["task_id"],
            trial["task_fingerprint"],
            trial["grader_fingerprint"],
            trial["policy_version"],
        )
    )
