from pathlib import Path

import pytest
from pydantic import ValidationError

from xeval.config.errors import ConfigurationError
from xeval.config.loading import load_tasks
from xeval.domain.rules import Condition, parse_path
from xeval.domain.tasks import BatchOptions, Task


def test_task_rejects_execution_repeat():
    with pytest.raises(ValidationError):
        Task.model_validate({"id": "test", "input": {"turns": [{"prompt": "hello"}]}, "repeat": 2})


@pytest.mark.parametrize("repeat", [0, -1, True, "2"])
def test_repeat_requires_positive_integer(repeat):
    with pytest.raises(ValidationError):
        BatchOptions(repeat=repeat)


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan"), True, "60"])
def test_turn_timeout_rejects_invalid_values(timeout):
    with pytest.raises(ValidationError):
        Task(id="test", input={"turns": [{"prompt": "hello", "timeout": timeout}]})


@pytest.mark.parametrize(
    "value",
    [{}, {"turns": []}, {"turns": [{"prompt": ""}]}, {"prompt": "a", "turns": [{"prompt": "b"}]}],
)
def test_conversation_requires_nonempty_unambiguous_inputs(value):
    with pytest.raises(ValidationError):
        Task(id="test", input=value)


def test_conversation_yaml_loading_and_default_timeout(tmp_path):
    manifest = tmp_path / "task.yaml"
    manifest.write_text(
        "id: conversation\ninput:\n  turns:\n"
        "    - prompt: first\n    - prompt: second\n      timeout: 90\n"
    )
    task = load_tasks(manifest)[0]
    assert [turn.prompt for turn in task.input.turns] == ["first", "second"]
    assert [turn.timeout for turn in task.input.turns] == [600, 90]
    assert Task(id="one-turn", input={"turns": [{"prompt": "hello"}]}).input.model_dump() == {
        "turns": [{"prompt": "hello", "timeout": 600}],
    }


def test_conditions_distinguish_explicit_null():
    assert Condition(equals=None).model_fields_set == {"equals"}
    with pytest.raises(ValidationError):
        Condition()


def test_paths():
    assert parse_path("items.0.name") == ["items", "0", "name"]
    assert parse_path("/a.b/~1~0") == ["a.b", "/~"]
    with pytest.raises(ValueError):
        parse_path("/broken~2")
    with pytest.raises(ValueError):
        parse_path("a..b")


def test_duplicate_task_ids_fail_preflight(tmp_path):
    for name in ["a", "b"]:
        (tmp_path / f"{name}.yaml").write_text("id: same\ninput:\n  turns:\n    - prompt: hello\n")
    with pytest.raises(ConfigurationError, match="unique"):
        load_tasks(tmp_path)


def test_examples_load():
    tasks = load_tasks(Path("examples/demo"))
    assert tasks
    assert all(task.input.text for task in tasks)


@pytest.mark.parametrize("value", [0, -1, True, "2"])
def test_concurrency_rejects_invalid_values(value):
    from xeval.domain.tasks import BatchOptions

    with pytest.raises(ValueError):
        BatchOptions(concurrency=value)


def test_package_and_suite_ignore_resource_yaml(tmp_path):
    for name in ("b", "a"):
        directory = tmp_path / name
        (directory / "files").mkdir(parents=True)
        (directory / "task.yaml").write_text(f"id: {name}\ninput:\n  turns:\n    - prompt: hello\n")
        (directory / "files" / "not-a-task.yaml").write_text("business: data\n")
    assert [task.id for task in load_tasks(tmp_path)] == ["a", "b"]
    task = load_tasks(tmp_path / "a")[0]
    assert task.id == "a"
    assert load_tasks(tmp_path / "a" / "task.yaml")[0].id == "a"


def test_package_layout_rejects_ambiguous_manifests_and_mixed_suites(tmp_path):
    directory = tmp_path / "a"
    directory.mkdir()
    content = "id: a\ninput:\n  turns:\n    - prompt: hello\n"
    (directory / "task.yaml").write_text(content)
    (directory / "task.yml").write_text(content)
    with pytest.raises(ConfigurationError, match="multiple task manifests"):
        load_tasks(tmp_path)
    (directory / "task.yml").unlink()
    (tmp_path / "standalone.yaml").write_text(content)
    with pytest.raises(ConfigurationError, match="cannot mix"):
        load_tasks(tmp_path)


@pytest.mark.parametrize(
    "graders",
    [
        [
            {
                "id": "a",
                "type": "model",
                "assertions": [{"kind": "text", "config": {"contains": "x"}}],
            }
        ],
        [{"type": "code", "id": "a", "assertions": []}],
        [{"type": "code", "id": "a", "assertions": [{"kind": "text", "config": {"contains": "x"}}]}]
        * 2,
    ],
)
def test_graders_reject_unsupported_types_empty_checks_and_duplicate_ids(graders):
    with pytest.raises(ValidationError):
        Task(id="a", input={"turns": [{"prompt": "hello"}]}, graders=graders)


def test_nested_groups_load_in_order_and_stop_at_task_boundaries(tmp_path):
    for group, name in [("b", "z"), ("a", "y"), ("a", "x")]:
        directory = tmp_path / "single-turn" / group / name
        directory.mkdir(parents=True)
        (directory / "task.yaml").write_text(
            f"id: {group}-{name}\ninput:\n  turns:\n    - prompt: hello\n"
        )
        nested = directory / "files" / "not-another-task"
        nested.mkdir(parents=True)
        (nested / "task.yaml").write_text("not a task")
    assert [task.id for task in load_tasks(tmp_path)] == ["a-x", "a-y", "b-z"]
    group = tmp_path / "single-turn" / "a"
    assert [task.id for task in load_tasks(group)] == ["a-x", "a-y"]
    assert load_tasks(group / "x")[0].id == "a-x"


def test_nested_group_discovery_ignores_reserved_hidden_and_symlink_directories(tmp_path):
    real = tmp_path / "group" / "one"
    real.mkdir(parents=True)
    (real / "task.yaml").write_text("id: valid\ninput:\n  turns:\n    - prompt: hello\n")
    for name in ("files", "environment", ".hidden"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "task.yaml").write_text("invalid")
    (tmp_path / "cycle").symlink_to(tmp_path, target_is_directory=True)
    assert [task.id for task in load_tasks(tmp_path)] == ["valid"]


def test_nested_groups_still_reject_duplicate_ids(tmp_path):
    for name in ("one", "two"):
        directory = tmp_path / name / "task-package"
        directory.mkdir(parents=True)
        (directory / "task.yaml").write_text(
            "id: duplicate\ninput:\n  turns:\n    - prompt: hello\n"
        )
    with pytest.raises(ConfigurationError, match="unique"):
        load_tasks(tmp_path)


def test_confirm_checkpoint_examples_stop_on_any_confirm():
    for path in sorted(Path("examples/demo").rglob("task.yaml")):
        task = load_tasks(path)[0]
        confirm = [
            condition for condition in task.stop_conditions if condition.id == "confirm-observed"
        ]
        if any(rule.event_type == "confirm" for rule in task.interactions):
            assert confirm == [], path
            continue
        if path.parent.name.endswith(("--verify-goal", "--open-app")):
            assert confirm == [], path
            assert task.interactions == [], path
            continue
        if not confirm:
            continue
        assert len(confirm) == 1, path
        assert confirm[0].kind == "event", path
        assert {
            field: predicate.equals for field, predicate in confirm[0].config.where.items()
        } == {
            "kind": "interaction",
            "interaction_type": "confirm",
        }, path
        assert all(rule.event_type != "confirm" for rule in task.interactions), path


def test_business_example_tasks_have_explicit_total_deadline_and_input_timeouts():
    for path in Path("examples").rglob("task.yaml"):
        if path.is_relative_to("examples/fixtures") or path.is_relative_to("examples/model-evals"):
            continue
        task = load_tasks(path)[0]
        deadlines = [condition for condition in task.stop_conditions if condition.kind == "timeout"]
        assert len(deadlines) == 1, path
        input_budget = sum(turn.timeout for turn in task.input.turns)
        assert deadlines[0].config.seconds >= input_budget, path
        assert all(turn.timeout > 0 for turn in task.input.turns), path


@pytest.mark.parametrize(
    "value",
    [
        {"prompt": "hello"},
        {"prompt": "hello", "timeout": 120},
        {"turns": [{"prompt": "hello"}], "timeout": 120},
        {"turns": None},
        {"turns": {"prompt": "hello"}},
        {"turns": [{}]},
        {"turns": [None]},
    ],
)
def test_task_input_only_accepts_an_explicit_nonempty_turns_list(value):
    with pytest.raises(ValidationError):
        Task(id="invalid-input", input=value)
