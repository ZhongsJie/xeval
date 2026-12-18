"""Discover and validate task packages before execution."""

from pathlib import Path

import yaml

from xeval.config.errors import ConfigurationError
from xeval.domain.tasks import LLMGrader, Task
from xeval.evaluation.template_engine import resolve_template


def find_task_manifest(path: Path) -> Path | None:
    """Return a package's manifest, or None for a directory of tasks."""
    manifests = [
        manifest for manifest in (path / "task.yaml", path / "task.yml") if manifest.is_file()
    ]
    if len(manifests) > 1:
        raise ConfigurationError(f"multiple task manifests: {path}")
    return manifests[0] if manifests else None


def discover_task_files(path: Path) -> list[Path]:
    """Find nested task packages without descending into task-owned resources.

    A manifest marks a package boundary. Other directories are grouping nodes;
    hidden, symlink, files and environment child directories are ignored. Flat
    standalone YAML files are loaded only where no nested tasks are discovered.

    Raises:
        ConfigurationError: If a directory mixes layouts or has two manifests.
        OSError: If the directory cannot be inspected.
    """
    manifest = find_task_manifest(path)
    if manifest is not None:
        return [manifest]
    nested = []
    for child in sorted(path.iterdir()):
        if (
            child.is_dir()
            and not child.is_symlink()
            and not child.name.startswith(".")
            and child.name not in {"files", "environment"}
        ):
            nested.extend(discover_task_files(child))
    flat = sorted([*path.glob("*.yaml"), *path.glob("*.yml")])
    if nested and flat:
        raise ConfigurationError(f"cannot mix task packages and flat YAML tasks: {path}")
    return nested or flat


def load_tasks(path: Path) -> list[Task]:
    """Load nested task groups, one task package, or standalone YAML.

    Discovery follows relative directory order and stops at task.yaml/task.yml
    package boundaries. Task resources, hidden and symlink child directories are
    not traversed. Flat YAML directories are supported without mixing
    them with nested task definitions. Selection never changes execution cwd.

    Raises:
        ConfigurationError: If discovery, layout, YAML or unique task IDs fail.
    """
    try:
        files = discover_task_files(path) if path.is_dir() else [path]
    except OSError as exc:
        raise ConfigurationError(f"cannot inspect task directory: {path}") from exc
    if not files:
        raise ConfigurationError(f"no YAML tasks found: {path}")
    tasks = []
    for file in files:
        try:
            value = yaml.safe_load(file.read_text(encoding="utf-8"))
            task = Task.model_validate(value)
            for grader in task.graders:
                if isinstance(grader, LLMGrader):
                    resolve_template(grader, file.parent)
            tasks.append(task)
        except (OSError, ValueError, yaml.YAMLError) as exc:
            raise ConfigurationError(f"invalid task {file}: {exc}") from exc
    ids = [task.id for task in tasks]
    if len(set(ids)) != len(ids):
        raise ConfigurationError("task IDs must be unique within the selected batch")
    return tasks
