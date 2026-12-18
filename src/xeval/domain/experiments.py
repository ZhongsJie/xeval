"""Define declared experimental identities and reproducibility manifests."""

from typing import Literal

from pydantic import Field, JsonValue

from xeval.domain.base import DisplayName, StrictModel
from xeval.domain.suites import SuiteDefinition


class ExperimentIdentity(StrictModel):
    """User-declared target and controlled conditions; None means unknown."""

    target_version: DisplayName | None = None
    tools_version: DisplayName | None = None
    environment_version: DisplayName | None = None
    identity: DisplayName | None = None
    clock: DisplayName | None = None
    tool_definitions: dict[str, JsonValue] | None = None


class ExperimentManifest(StrictModel):
    """Stable public content identities and explicit execution conditions.

    fingerprint_version identifies the predicate serialization used for content
    identities. Missing provenance remains unknown for controlled comparisons.
    """

    schema_version: Literal[1] = 1
    fingerprint_version: Literal["explicit-predicates-v1"] | None = None
    identity: ExperimentIdentity = Field(default_factory=ExperimentIdentity)
    suite: SuiteDefinition | None = None
    task_fingerprints: dict[str, str]
    suite_fingerprint: str
    target_fingerprint: str | None = None
    tools_fingerprint: str | None = None
    connection_fingerprint: str
    policy_version: str
    scoring_fingerprint: str
    concurrency: int = Field(ge=1)
    repeat: int = Field(ge=1)


class Comparability(StrictModel):
    """A controlled comparison decision without a quality-improvement claim."""

    status: Literal["comparable", "not_comparable", "unknown"]
    variable: str | None = None
    differences: list[str] = Field(default_factory=list)
    unknown: list[str] = Field(default_factory=list)
