"""Expose offline Task and built-in Grader catalogs using canonical loaders."""

from pathlib import Path

from pydantic import TypeAdapter

from xeval.config.errors import ConfigurationError
from xeval.config.loading import load_tasks
from xeval.domain.rules import Assertion
from xeval.domain.tasks import LLMGrader, select_tasks
from xeval.evaluation.template_engine import builtin_templates


def task_catalog(path: Path, search: str = "", tags: list[str] | None = None) -> list[dict]:
    """Return validated tasks matching ID/name text and every exact tag."""
    tasks = select_tasks(load_tasks(path), tags or ())
    return [
        {
            "id": task.id,
            "name": task.name,
            "tags": task.tags,
            "turns": len(task.input.turns),
            "graders": len(task.graders),
            "grader_types": sorted({grader.type for grader in task.graders}),
        }
        for task in tasks
        if search.casefold() in f"{task.id} {task.name or ''}".casefold()
    ]


def task_details(path: Path, identifier: str) -> dict:
    """Return a selected Task and its pinned templates, or reject an unknown ID."""
    for task in load_tasks(path):
        if task.id == identifier:
            value = task.model_dump(mode="json")
            value["templates"] = {
                grader.id: grader.resolved_template.snapshot()
                for grader in task.graders
                if isinstance(grader, LLMGrader) and grader.resolved_template is not None
            }
            return value
    raise ConfigurationError("Task ID not found in the selected source")


def grader_catalog() -> list[dict]:
    """Describe the actual code schema and packaged model templates offline."""
    return [
        {
            "name": "code",
            "type": "code",
            "description": "Conjunctive deterministic assertions over public observations.",
            "schema": TypeAdapter(Assertion).json_schema(),
        },
        *[
            {
                **template.model_dump(mode="json"),
                "type": "llm",
                "custom": name == "Custom",
            }
            for name, template in builtin_templates().items()
        ],
    ]
