"""Resolve maintained evaluation sets using the canonical Task loader."""

from pathlib import Path

import yaml

from xeval.config.errors import ConfigurationError
from xeval.config.loading import load_tasks
from xeval.domain.suites import SuiteDefinition
from xeval.domain.tasks import Task


def load_suite(path: Path) -> tuple[SuiteDefinition, list[Task]]:
    """Validate a Suite and resolve each exact member relative to its manifest.

    Sources are fully validated before selecting a member. Shared sources are
    loaded once. Missing members or invalid definitions raise ConfigurationError.
    This function acquires no runtime connections and creates no files.
    """
    try:
        definition = SuiteDefinition.model_validate(
            yaml.safe_load(path.read_text(encoding="utf-8"))
        )
        sources: dict[Path, dict[str, Task]] = {}
        tasks = []
        for member in definition.tasks:
            source = (path.parent / member.path).resolve()
            if source not in sources:
                sources[source] = {task.id: task for task in load_tasks(source)}
            if member.id not in sources[source]:
                raise ValueError(f"Suite Task ID not found: {member.id}")
            tasks.append(sources[source][member.id])
        return definition, tasks
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise ConfigurationError(f"Invalid Suite {path}: {error}") from error
