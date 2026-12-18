"""Load one hierarchical TOML runtime configuration without environment merging."""

import tomllib
from pathlib import Path

from pydantic import Field, SecretStr, ValidationError, field_validator

from xeval.config.agent import ConnectionConfig
from xeval.config.connection import ConnectionProfile, resolve_connection
from xeval.config.errors import ConfigurationError
from xeval.config.evaluation_model import EvaluationModelConfig, EvaluationModelSettings
from xeval.domain.base import StrictModel
from xeval.domain.experiments import ExperimentIdentity


class EvaluationModelAuth(StrictModel):
    """Optional Evaluation model authentication held separately from Agent credentials."""

    api_key: SecretStr | None = Field(default=None, min_length=1, repr=False, exclude=True)

    @field_validator("api_key")
    @classmethod
    def validate_api_key(cls, value: SecretStr | None) -> SecretStr | None:
        """Require nonblank ASCII when model authentication is configured."""
        if value is not None:
            key = value.get_secret_value()
            if not key.strip() or not key.isascii() or any(ord(char) < 32 for char in key):
                raise ValueError("invalid model authentication key")
        return value


class EvaluationModelProfile(EvaluationModelSettings):
    """Model endpoint settings with a separate private authentication table."""

    auth: EvaluationModelAuth = Field(default_factory=EvaluationModelAuth, repr=False, exclude=True)


class ReportSettings(StrictModel):
    """Optional report navigation settings shared by CLI and runtime config."""

    session_url_template: str = ""


def load_report_settings(path: Path) -> ReportSettings:
    """Read report settings without requiring Agent credentials or connections."""
    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
        return ReportSettings.model_validate(data.get("report", {}))
    except (OSError, ValueError):
        raise ConfigurationError(f"Invalid report configuration: {path}") from None


class RuntimeProfile(StrictModel):
    """The complete user-facing configuration with mandatory Agent settings."""

    agent: ConnectionProfile
    report: ReportSettings = Field(default_factory=ReportSettings)
    experiment: ExperimentIdentity = Field(default_factory=ExperimentIdentity)
    evaluation_model: EvaluationModelProfile | None = None


class RuntimeConfig(StrictModel):
    """Resolved Agent and optional evaluation model settings."""

    agent: ConnectionConfig
    report: ReportSettings = Field(default_factory=ReportSettings)
    experiment: ExperimentIdentity = Field(default_factory=ExperimentIdentity)
    evaluation_model: EvaluationModelConfig | None = None


def load_config(path: Path) -> RuntimeConfig:
    """Read exactly one TOML file, validating all sections before execution.

    No dotenv files or process environment values are consulted. Secrets belong
    to this file and are excluded from resolved snapshots and representations.

    Raises:
        ConfigurationError: On unreadable/malformed TOML or invalid fields.
            Error messages never include source excerpts or supplied values.
    """
    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
    except (OSError, UnicodeError):
        raise ConfigurationError(f"Cannot read TOML configuration: {path}") from None
    except tomllib.TOMLDecodeError:
        raise ConfigurationError(f"Invalid TOML configuration: {path}") from None
    try:
        profile = RuntimeProfile.model_validate(data)
    except ValidationError as error:
        fields = [
            ".".join(map(str, detail["loc"])) or "configuration"
            for detail in error.errors(
                include_input=False, include_context=False, include_url=False
            )
        ]
        raise ConfigurationError(f"Invalid configuration {path}: " + ", ".join(fields)) from None
    agent = resolve_connection(profile.agent, path)
    evaluation_model = None
    if profile.evaluation_model is not None:
        evaluation_model = EvaluationModelConfig(
            **profile.evaluation_model.model_dump(exclude={"auth"}),
            api_key=profile.evaluation_model.auth.api_key,
            headers=profile.evaluation_model.headers,
        )
    return RuntimeConfig(
        agent=agent,
        evaluation_model=evaluation_model,
        experiment=profile.experiment,
        report=profile.report,
    )


def load_evaluation_model_config(path: Path) -> EvaluationModelConfig | None:
    """Load only scoring settings; Agent settings and credentials are not required."""
    try:
        with path.open("rb") as stream:
            value = tomllib.load(stream)
        if "evaluation_model" not in value:
            return None
        profile = EvaluationModelProfile.model_validate(value["evaluation_model"])
        return EvaluationModelConfig(
            **profile.model_dump(exclude={"auth"}),
            api_key=profile.auth.api_key,
            headers=profile.headers,
        )
    except (OSError, ValueError):
        raise ConfigurationError(f"Invalid scoring configuration: {path}") from None
