"""Enforce the dependency rules that keep execution and scoring replaceable."""

import ast
from pathlib import Path

import pytest


@pytest.mark.parametrize("package", ["domain", "execution", "evaluation", "viewer"])
def test_modules_respect_architecture_dependencies(package):
    root = Path(__file__).resolve().parents[3] / "src" / "xeval"
    for path in (root / package).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            modules = []
            if isinstance(node, ast.ImportFrom) and node.module:
                modules.append(node.module)
            elif isinstance(node, ast.Import):
                modules.extend(alias.name for alias in node.names)
            for module in modules:
                if package == "domain":
                    assert not module.startswith("xeval.") or module.startswith("xeval.domain."), (
                        path
                    )
                    assert module.split(".")[0] not in {"httpx", "typer", "rich"}, path
                elif package == "execution":
                    assert not module.startswith(("xeval.application", "xeval.viewer")), path
                    assert (
                        not module.startswith("xeval.evaluation")
                        or module == "xeval.evaluation.usage"
                    ), path
                elif package == "evaluation":
                    assert not module.startswith(
                        ("xeval.adapters", "xeval.execution", "xeval.application", "xeval.viewer")
                    ), path
                else:
                    if module.startswith("xeval.application"):
                        assert module in {
                            "xeval.application.queries",
                            "xeval.application.report_models",
                        }, path
                    assert not module.startswith(("xeval.adapters", "xeval.execution")), path
