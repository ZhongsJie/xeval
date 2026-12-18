"""Validate classification metadata and exact Task selection semantics."""

import pytest
from pydantic import ValidationError

from xeval.config.errors import ConfigurationError
from xeval.config.loading import load_tasks
from xeval.domain.tasks import Task, select_tasks


def test_tags_default_independently_and_preserve_normalized_order():
    first = Task(id="first", input={"turns": [{"prompt": "hello"}]})
    second = Task(id="second", input=first.input)
    first.tags.append("smoke")
    assert second.tags == []
    task = Task(id="tagged", input=first.input, tags=[" smoke ", " 人员查询 ", "Smoke"])
    assert task.tags == ["smoke", "人员查询", "Smoke"]
    assert task.model_dump(mode="json")["tags"] == task.tags


@pytest.mark.parametrize(
    "tags", [None, "smoke", {}, [1], [True], [None], [""], [" \t"], ["smoke", " smoke "]]
)
def test_invalid_tags_fail_yaml_preflight(tmp_path, tags):
    import yaml

    path = tmp_path / "task.yaml"
    path.write_text(
        yaml.safe_dump({"id": "invalid", "input": {"turns": [{"prompt": "hello"}]}, "tags": tags})
    )
    with pytest.raises(ConfigurationError, match="tags"):
        load_tasks(path)


def test_tag_selection_is_an_exact_intersection():
    tasks = [
        Task(id="both", input={"turns": [{"prompt": "hello"}]}, tags=["smoke", "人员"]),
        Task(id="one", input={"turns": [{"prompt": "hello"}]}, tags=["smoke"]),
        Task(id="neither", input={"turns": [{"prompt": "hello"}]}),
    ]
    assert select_tasks(tasks) == tasks
    assert [task.id for task in select_tasks(tasks, ["smoke"])] == ["both", "one"]
    assert [task.id for task in select_tasks(tasks, [" smoke ", "人员"])] == ["both"]
    assert select_tasks(tasks, ["Smoke"]) == []
    assert select_tasks(tasks, ["smok"]) == []
    with pytest.raises(ValidationError):
        select_tasks(tasks, [" "])
