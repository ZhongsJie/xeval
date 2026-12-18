"""Typed declarative evaluator definitions, identities and prepared requests."""

import re
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field, JsonValue, model_validator

from xeval.domain.base import DisplayName, StrictModel

ObservationField = Literal[
    "input", "output", "transcript", "steps", "plan", "reference", "execution"
]
_ALLOWED_TEMPLATE_VARIABLES = {
    "input",
    "output",
    "transcript",
    "steps",
    "plan",
    "reference",
    "execution",
    "criteria",
    "parameters",
    "observations",
}
TEMPLATE_VARIABLE_PATTERN = re.compile(r"{{\s*([a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)*)\s*}}")


class EvaluationTemplate(StrictModel):
    """A versioned prompt, explicit evidence requirements and scoring criteria."""

    name: DisplayName
    version: DisplayName
    description: DisplayName
    required: list[ObservationField] = Field(default_factory=list)
    requires_terminal: bool = False
    prompt: DisplayName
    criteria: DisplayName
    choice_scores: (
        dict[DisplayName, Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]] | None
    ) = None

    @model_validator(mode="after")
    def validate_variables(self) -> "EvaluationTemplate":
        """Reject unsupported expressions, duplicate inputs and invalid choice maps."""
        variables = set(TEMPLATE_VARIABLE_PATTERN.findall(self.prompt))
        remainder = TEMPLATE_VARIABLE_PATTERN.sub("", self.prompt)
        unsupported = {
            name
            for name in variables
            if name not in _ALLOWED_TEMPLATE_VARIABLES and not name.startswith("parameters.")
        }
        if unsupported or "{{" in remainder or "}}" in remainder:
            raise ValueError("unsupported template variable or expression")
        if "criteria" not in variables:
            raise ValueError("prompt must reference criteria")
        if len(set(self.required)) != len(self.required) or set(self.required) - variables:
            raise ValueError("required inputs must be unique and referenced by the prompt")
        if self.choice_scores is not None and not self.choice_scores:
            raise ValueError("choice_scores must contain at least one label")
        return self


@dataclass(frozen=True)
class ResolvedTemplate:
    """A frozen selection retaining exact template identity and reviewed contents."""

    definition: EvaluationTemplate
    sha256: str
    source: str

    def snapshot(self) -> dict[str, JsonValue]:
        """Return the template definition and identity for independent audit."""
        return {
            "sha256": self.sha256,
            "source": self.source,
            "definition": self.definition.model_dump(mode="json"),
        }


@dataclass(frozen=True)
class EvaluationRequest:
    """A rendered request with explicit disclosure and deterministic score mapping."""

    system_prompt: str
    user_prompt: str
    choice_scores: dict[str, float] | None
    observations: dict[str, JsonValue]
    template: dict[str, JsonValue]
