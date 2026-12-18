"""Verify reproducible identities and explicit controlled-comparison decisions."""

from pathlib import Path

from pydantic import SecretStr

from tests.integration.test_architecture import connection, task
from xeval.config.agent import ConnectionConfig
from xeval.config.loading import load_tasks
from xeval.domain.experiments import ExperimentIdentity
from xeval.evaluation.experiments import compare_experiments, experiment_manifest


def identity(**changes) -> ExperimentIdentity:
    """Declare every controlled identity for an otherwise comparable experiment."""
    return ExperimentIdentity.model_validate(
        {
            "target_version": "agent-v1",
            "tools_version": "tools-v1",
            "environment_version": "fixture-v1",
            "identity": "test-user",
            "clock": "2026-10-31T00:00:00Z",
            "tool_definitions": {"search": {"parameters": {"type": "string"}}},
            **changes,
        }
    )


def manifest(**changes):
    """Compute the manifest through the same public function as batch execution."""
    return experiment_manifest([task()], connection().snapshot(), identity(**changes), None, 3, 1)


def test_credentials_do_not_change_public_fingerprints():
    first = connection()
    second = ConnectionConfig(
        base_url=first.base_url,
        token=SecretStr("different-secret"),
        send_headers={"private": SecretStr("private-value")},
    )
    left = experiment_manifest([task()], first.snapshot(), identity(), None, 1, 1)
    right = experiment_manifest([task()], second.snapshot(), identity(), None, 1, 1)
    assert left == right
    assert "secret" not in left.model_dump_json() and "private-value" not in right.model_dump_json()


def test_unknown_conditions_are_never_inferred_from_an_identical_endpoint():
    unknown = experiment_manifest(
        [task()], connection().snapshot(), ExperimentIdentity(), None, 1, 1
    )
    verdict = compare_experiments(unknown, unknown)
    assert verdict.status == "unknown" and "target_version" in verdict.unknown
    assert compare_experiments(manifest(), manifest()).status == "comparable"
    assert (
        compare_experiments(manifest(), manifest(target_version="agent-v2")).status
        == "not_comparable"
    )
    assert (
        compare_experiments(
            manifest(), manifest(target_version="agent-v2"), "target_version"
        ).status
        == "comparable"
    )
    assert (
        compare_experiments(
            manifest(), manifest(environment_version="fixture-v2"), "target_version"
        ).status
        == "not_comparable"
    )


def test_task_and_tool_content_changes_are_detected_even_when_ids_are_unchanged():
    left = manifest()
    changed = task()
    changed.input.turns[0].prompt = "Different question"
    right = experiment_manifest([changed], connection().snapshot(), identity(), None, 3, 1)
    assert left.suite_fingerprint != right.suite_fingerprint
    assert compare_experiments(left, right).status == "not_comparable"
    tools = manifest(tool_definitions={"search": {"parameters": {"type": "integer"}}})
    assert "tool_definitions" in compare_experiments(left, tools).differences


def test_template_contents_change_suite_and_scoring_identity(tmp_path: Path):
    (tmp_path / "task.yaml").write_text(
        "id: rubric\ninput:\n  turns:\n    - prompt: Test\ngraders:\n"
        "  - id: quality\n    type: llm\n    evaluator: Custom\n    template: quality.yaml\n"
    )
    template = tmp_path / "quality.yaml"
    text = (
        'name: Quality\nversion: "1"\ndescription: Check quality.\n'
        'criteria: FIRST\nprompt: "{{output}} {{criteria}}"\n'
    )
    template.write_text(text)
    first = experiment_manifest(load_tasks(tmp_path), {}, identity(), {"model": "fixture"}, 1, 1)
    template.write_text(text.replace("FIRST", "SECOND"))
    second = experiment_manifest(load_tasks(tmp_path), {}, identity(), {"model": "fixture"}, 1, 1)
    assert first.suite_fingerprint != second.suite_fingerprint
    assert first.scoring_fingerprint != second.scoring_fingerprint


def test_suite_order_is_stable_and_execution_controls_are_recorded():
    first, second = task(), task()
    second.id = "second"
    left = experiment_manifest([first, second], {}, identity(), None, 1, 1)
    right = experiment_manifest([second, first], {}, identity(), None, 5, 1)
    assert left.suite_fingerprint == right.suite_fingerprint
    assert compare_experiments(left, right).status == "comparable"
    right.concurrency = 2
    assert "concurrency" in compare_experiments(left, right).differences


def test_scoring_credentials_do_not_change_scoring_identity():
    from xeval.config.evaluation_model import EvaluationModelConfig
    from xeval.domain.tasks import Task

    definition = task().model_dump(mode="json")
    definition["graders"] = [{"id": "quality", "type": "llm", "evaluator": "GoalAccuracy"}]
    selected = Task.model_validate(definition)
    first = EvaluationModelConfig(
        base_url="http://model.test/v1", model="fixture", api_key=SecretStr("first")
    )
    second = EvaluationModelConfig(
        base_url="http://model.test/v1", model="fixture", api_key=SecretStr("second")
    )
    left = experiment_manifest([selected], {}, identity(), first.snapshot(), 1, 1)
    right = experiment_manifest([selected], {}, identity(), second.snapshot(), 1, 1)
    assert left.scoring_fingerprint == right.scoring_fingerprint


def test_explicit_null_predicate_changes_task_suite_and_scoring_fingerprints():
    from xeval.domain.matching import matches_fields
    from xeval.domain.rules import Condition
    from xeval.domain.tasks import Task

    definitions = []
    for condition in ({"exists": True}, {"exists": True, "equals": None}):
        definitions.append(
            Task.model_validate(
                {
                    "id": "conditional",
                    "input": {"turns": [{"prompt": "Question"}]},
                    "graders": [
                        {
                            "id": "answer",
                            "type": "code",
                            "assertions": [
                                {"kind": "event", "config": {"require": {"output": condition}}}
                            ],
                        }
                    ],
                }
            )
        )
    assert matches_fields({"output": "answer"}, {"output": Condition(exists=True)})
    assert not matches_fields({"output": "answer"}, {"output": Condition(exists=True, equals=None)})
    left, right = [
        experiment_manifest([selected], {}, identity(), None, 1, 1) for selected in definitions
    ]
    assert left.task_fingerprints != right.task_fingerprints
    assert left.suite_fingerprint != right.suite_fingerprint
    assert left.scoring_fingerprint != right.scoring_fingerprint
    assert compare_experiments(left, right).status == "not_comparable"


def test_comparison_keeps_unversioned_fingerprint_semantics_unknown():
    left, right = manifest(), manifest()
    left.fingerprint_version = None
    result = compare_experiments(left, right)
    assert result.status == "unknown"
    assert result.unknown == ["fingerprint_version"]
    right.fingerprint_version = None
    assert compare_experiments(left, right).status == "unknown"
