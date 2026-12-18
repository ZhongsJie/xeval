"""Define explicit, versioned evaluation sets independently of their execution."""

from typing import Literal

from pydantic import Field, model_validator

from xeval.domain.base import DisplayName, StrictModel


class SuiteTask(StrictModel):
    """Select one exact Task ID from a Suite-relative task source."""

    id: DisplayName
    path: DisplayName


class SuiteDefinition(StrictModel):
    """A maintained evaluation set with explicit membership and responsibility."""

    kind: Literal["suite"]
    id: DisplayName
    version: DisplayName
    owner: DisplayName
    purpose: Literal["smoke", "regression", "capability"]
    name: DisplayName | None = None
    tasks: list[SuiteTask] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_members(self) -> "SuiteDefinition":
        """Reject duplicate Task IDs before any evaluation is started."""
        identifiers = [member.id for member in self.tasks]
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("Suite Task IDs must be unique")
        return self
