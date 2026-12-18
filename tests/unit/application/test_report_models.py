"""Validate frozen model scoring definitions without accessing source files."""

from copy import deepcopy

import pytest

from xeval.application.report_models import ScoringConfiguration
from xeval.domain.tasks import LLMGrader
from xeval.evaluation.template_engine import resolve_template


@pytest.fixture
def configuration() -> dict:
    """Build the actual snapshot shape emitted by assessment persistence."""
    grader = LLMGrader(id="quality", type="llm", evaluator="GoalAccuracy")
    definition = grader.model_dump(mode="json")
    definition["resolved_template"] = resolve_template(grader).snapshot()
    return {
        "schema_version": 1,
        "graders": [definition],
        "runner_versions": {"llm": "1"},
        "evaluation_model": None,
    }


def test_frozen_model_definition_needs_no_template_reload(configuration, monkeypatch):
    def forbidden(*args, **kwargs):
        """Reject reopening a template while inspecting a saved definition."""
        raise AssertionError("Saved scoring inspection must use its frozen template")

    monkeypatch.setattr("xeval.evaluation.template_engine.resolve_template", forbidden)
    assert ScoringConfiguration.model_validate(configuration).graders == configuration["graders"]


@pytest.mark.parametrize("damage", ["missing", "template", "definition", "duplicate"])
def test_invalid_saved_model_definitions_are_rejected(configuration, damage):
    definition = configuration["graders"][0]
    if damage == "missing":
        del definition["resolved_template"]
    elif damage == "template":
        definition["resolved_template"]["definition"]["prompt"] = 123
    elif damage == "definition":
        definition["threshold"] = "broken"
    else:
        configuration["graders"].append(deepcopy(definition))
    with pytest.raises(ValueError):
        ScoringConfiguration.model_validate(configuration)


@pytest.mark.parametrize(
    "model,value",
    [
        (
            "GradeFact",
            {
                "grader_id": "q",
                "status": "error",
                "issue": None,
                "score": 0.5,
                "threshold": None,
                "reason_preview": "reason",
                "reason_truncated": False,
            },
        ),
        (
            "GradeFact",
            {
                "grader_id": "q",
                "status": "passed",
                "issue": "new_issue",
                "score": 0.5,
                "threshold": None,
                "reason_preview": "reason",
                "reason_truncated": False,
            },
        ),
        (
            "TrialGraderCell",
            {
                "grader_id": "q",
                "present": True,
                "bucket": "passed",
                "status": "passed",
                "issue": None,
                "score": 1.2,
                "threshold": 0.8,
                "assertions_passed": 1,
                "assertions_total": 1,
            },
        ),
        (
            "ScoreSummary",
            {"counts": {"unknown_state": 2}, "total": 2, "entries": [], "reason_preview": ""},
        ),
        (
            "TaskGraderCell",
            {
                "grader_id": "q",
                "counts": {"passed": -1},
                "score": {"value": 0.0, "known": 0, "total": 1},
                "assertions_passed": 0,
                "assertions_total": 0,
                "assertion_grades": 0,
                "recorded_count": 0,
                "total_trials": 1,
            },
        ),
    ],
)
def test_nested_report_facts_reject_invalid_status_score_and_counts(model, value):
    from xeval.application import report_models

    with pytest.raises(ValueError):
        getattr(report_models, model).model_validate(value)
