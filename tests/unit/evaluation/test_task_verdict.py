"""Task verdicts require every planned repetition to pass successfully."""

import pytest

from xeval.evaluation.policy import task_verdict


@pytest.mark.parametrize(
    "states, planned, expected",
    [
        ([], 2, "not-started"),
        ([("completed", "passed")], 1, "passed"),
        ([("completed", "passed"), ("completed", "passed")], 2, "passed"),
        ([("completed", "passed")], 2, "not-passed"),
        ([("completed", "passed"), ("completed", "failed")], 2, "not-passed"),
        ([("completed", "failed")], 1, "not-passed"),
        ([("error", "passed")], 1, "not-passed"),
        ([("blocked", "indeterminate")], 1, "not-passed"),
        ([("cancelled", "indeterminate")], 1, "not-passed"),
        ([("completed", "not_evaluated")], 1, "not-passed"),
    ],
)
def test_task_result_accounts_for_execution_evaluation_and_planned_trials(
    states, planned, expected
):
    trials = [
        {
            "assessment_status": "completed",
            "execution_status": execution,
            "evaluation_status": evaluation,
        }
        for execution, evaluation in states
    ]
    assert task_verdict(trials, planned) == expected
