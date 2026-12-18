"""Shared strict schema primitives without evaluation or transport dependencies."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class StrictModel(BaseModel):
    """A record rejecting unknown fields and implicit scalar conversion."""

    model_config = ConfigDict(extra="forbid", strict=True, populate_by_name=True)
