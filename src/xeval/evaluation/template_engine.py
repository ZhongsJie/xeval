"""Resolve declarative YAML evaluators and prepare provider-independent requests."""

import hashlib
import json
from importlib.resources import files
from pathlib import Path

import yaml
from pydantic import JsonValue, ValidationError

from xeval.config.errors import ConfigurationError
from xeval.domain.observations import EvaluationRecord
from xeval.domain.tasks import LLMGrader
from xeval.domain.templates import (
    TEMPLATE_VARIABLE_PATTERN,
    EvaluationRequest,
    EvaluationTemplate,
    ResolvedTemplate,
)

_BUILTIN_TEMPLATE_FILES = {
    "TaskCompletion": "task_completion.yaml",
    "GoalAccuracy": "goal_accuracy.yaml",
    "StepEfficiency": "step_efficiency.yaml",
    "PlanQuality": "plan_quality.yaml",
    "PlanAdherence": "plan_adherence.yaml",
    "Factuality": "factuality.yaml",
    "Custom": "custom.yaml",
}


class InsufficientObservationsError(ValueError):
    """A template requires canonical observations that were not captured."""


def resolve_template(grader: LLMGrader, task_directory: Path | None = None) -> ResolvedTemplate:
    """Resolve and validate YAML once, relative to the manifest for custom files.

    Raises:
        ConfigurationError: On unreadable files, invalid YAML/schema or a missing
            manifest-relative base. Errors do not echo template source text.
    """
    if grader.resolved_template is not None:
        return grader.resolved_template
    try:
        if grader.template:
            if task_directory is None:
                raise ConfigurationError("Custom templates require a task manifest directory")
            path = Path(grader.template)
            if path.is_absolute():
                raise ConfigurationError("Custom template paths must be task-relative")
            path = (task_directory / path).resolve()
            if not path.is_relative_to(task_directory.resolve()):
                raise ConfigurationError("Custom template must remain inside its task package")
            text = path.read_text(encoding="utf-8")
            source = grader.template
        else:
            filename = _BUILTIN_TEMPLATE_FILES[grader.evaluator]
            text = files("xeval.evaluation.templates").joinpath(filename).read_text("utf-8")
            source = "builtin:" + grader.evaluator
        definition = EvaluationTemplate.model_validate(yaml.safe_load(text))
        for variable in TEMPLATE_VARIABLE_PATTERN.findall(definition.prompt):
            if variable.startswith("parameters."):
                _parameter_value(grader.parameters, variable)
    except (OSError, UnicodeError, yaml.YAMLError, ValidationError):
        raise ConfigurationError(f"Invalid or unreadable template for grader {grader.id}") from None
    resolved = ResolvedTemplate(definition, hashlib.sha256(text.encode()).hexdigest(), source)
    grader.resolved_template = resolved
    return resolved


def prepare_evaluation(grader: LLMGrader, record: EvaluationRecord) -> EvaluationRequest:
    """Render selected canonical data exactly once; never evaluate template code.

    Missing required observations raise InsufficientObservationsError before a model
    request. Only referenced values are disclosed. JSON quoting preserves data
    boundaries and placeholder-like content is never rendered a second time.
    """
    resolved = resolve_template(grader)
    definition = resolved.definition
    observations = record.model_dump(mode="json")
    observations["reference"] = grader.reference
    selected = {key: observations[key] for key in grader.include}
    if resolved.source == "builtin:Custom":
        for key in grader.include:
            if not observations[key]:
                raise InsufficientObservationsError(f"No observed {key} available for this grader")
    for key in definition.required:
        if not observations[key]:
            raise InsufficientObservationsError(f"Evaluator {grader.evaluator} requires {key}")
    if definition.requires_terminal and not record.execution.terminal_observed:
        raise InsufficientObservationsError(
            f"Evaluator {grader.evaluator} requires a terminal observation"
        )
    criteria = definition.criteria + ("\nTask criteria:\n" + grader.rubric if grader.rubric else "")
    values = {
        **observations,
        "observations": {"execution": observations["execution"], **selected},
        "criteria": criteria,
        "parameters": grader.parameters,
    }
    variables = set(TEMPLATE_VARIABLE_PATTERN.findall(definition.prompt))
    disclosed = {
        name: _parameter_value(grader.parameters, name)
        if name.startswith("parameters.")
        else values[name]
        for name in sorted(variables)
    }
    prompt = TEMPLATE_VARIABLE_PATTERN.sub(
        lambda match: json.dumps(disclosed[match[1]], ensure_ascii=False), definition.prompt
    )
    contract = yaml.safe_load(
        files("xeval.evaluation.templates").joinpath("contract.yaml").read_text("utf-8")
    )
    system = (
        contract["system_prompt"]
        + contract["choice_response" if definition.choice_scores else "numeric_response"]
    )
    if definition.choice_scores:
        system += "\nAllowed choice scores: " + json.dumps(definition.choice_scores)
    return EvaluationRequest(
        system, prompt, definition.choice_scores, disclosed, resolved.snapshot()
    )


def _parameter_value(parameters: dict[str, JsonValue], variable: str) -> JsonValue:
    """Resolve dictionary keys only, never Python attributes or executable code."""
    value: JsonValue = parameters
    for key in variable.split(".")[1:]:
        if not isinstance(value, dict) or key not in value:
            raise ConfigurationError(f"Missing custom template parameter: {variable}")
        value = value[key]
    return value


def builtin_templates() -> dict[str, EvaluationTemplate]:
    """Read the authoritative built-in catalog from installed package resources.

    The Custom entry is a generic rubric template, not a fixed capability.
    Invalid or unreadable package resources raise ConfigurationError.
    """
    try:
        return {
            name: EvaluationTemplate.model_validate(
                yaml.safe_load(
                    files("xeval.evaluation.templates").joinpath(filename).read_text("utf-8")
                )
            )
            for name, filename in _BUILTIN_TEMPLATE_FILES.items()
        }
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as error:
        raise ConfigurationError("Invalid or unreadable built-in template catalog") from error
