"""Define evaluation model settings and secret-safe snapshots."""

import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator

from xeval.domain.base import StrictModel


class EvaluationModelSettings(StrictModel):
    """Common Chat Completions settings and bounded evaluation model resource limits."""

    base_url: str
    model: str = Field(min_length=1)
    verify_tls: bool = True
    timeout: float = Field(default=60, gt=0, allow_inf_nan=False)
    concurrency: int = Field(default=2, gt=0)
    temperature: float | None = Field(default=0, ge=0, le=2, allow_inf_nan=False)
    send_temperature: bool = True
    max_tokens: int = Field(default=1024, gt=0)
    token_limit_parameter: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    max_input_chars: int = Field(default=32000, gt=0)
    max_response_chars: int = Field(default=16000, gt=0)
    headers: dict[str, SecretStr] = Field(default_factory=dict, exclude=True, repr=False)

    @field_validator("headers")
    @classmethod
    def validate_headers(cls, value: dict[str, SecretStr]) -> dict[str, SecretStr]:
        """Normalize custom HTTP headers and reject invalid or conflicting names.

        Header values remain private. Case-insensitive duplicates and transport
        framing overrides are rejected before any model request is sent.
        """
        normalized = {}
        for name, secret in value.items():
            text = secret.get_secret_value()
            header_name = name.lower()
            if (
                not re.fullmatch(r"[!#$%&'*+.^_`|~0-9a-zA-Z-]+", name)
                or header_name in {"host", "content-length", "transfer-encoding"}
                or header_name in normalized
                or not text.strip()
                or not text.isascii()
                or any(ord(char) < 32 or ord(char) == 127 for char in text)
            ):
                raise ValueError("invalid evaluation model header")
            normalized[header_name] = secret
        return normalized

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        """Accept an HTTP API base path without credentials, query or fragment."""
        url = urlsplit(value)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise ValueError(
                "evaluation_model.base_url requires HTTP(S), without credentials/query/fragment"
            )
        return value.rstrip("/")


class EvaluationModelConfig(EvaluationModelSettings):
    """Resolved model settings excluding API keys from snapshots and repr."""

    api_key: SecretStr | None = Field(default=None, exclude=True, repr=False)

    def snapshot(self) -> dict:
        """Return credential-free settings for grading audit and reproducibility."""
        return self.model_dump(mode="json")
