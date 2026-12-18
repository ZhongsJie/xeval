"""Validate resolved settings owned by the x-agent protocol family."""

import re
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator

from xeval.domain.base import StrictModel


class ConnectionConfig(StrictModel):
    """Connection settings whose snapshots never include the authentication token."""

    base_url: str
    adapter: Literal["xagent", "xagent-workstation"] = "xagent"
    token: SecretStr = Field(repr=False, exclude=True)
    verify_tls: bool = True
    use_environment_proxy: bool = False
    tool_aliases: dict[str, str] = Field(default_factory=dict)
    session_url: str | None = None
    send_messages_url: str | None = None
    stream_events_url: str | None = None
    origin: str = Field(default="xeval", min_length=1)
    send_data: dict[str, Any] = Field(default_factory=dict)
    send_headers: dict[str, SecretStr] = Field(default_factory=dict, repr=False, exclude=True)
    common_headers: dict[str, SecretStr] = Field(default_factory=dict, repr=False, exclude=True)

    @field_validator("session_url", "send_messages_url", "stream_events_url")
    @classmethod
    def validate_endpoint(cls, value: str | None) -> str | None:
        """Accept absolute HTTP endpoints without credentials, queries or fragments."""
        if value is None:
            return None
        url = urlsplit(value)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or any(char in value.replace("{sessionId}", "") for char in "{}")
        ):
            raise ValueError("invalid endpoint URL")
        return value

    @field_validator("stream_events_url")
    @classmethod
    def validate_stream_template(cls, value: str | None) -> str | None:
        """Require exactly one session placeholder in an explicit stream URL."""
        if value is not None and value.count("{sessionId}") != 1:
            raise ValueError("stream URL requires one {sessionId} placeholder")
        return value

    @field_validator("send_data")
    @classmethod
    def validate_send_data(cls, value: dict[str, Any]) -> dict[str, Any]:
        """Keep prompts and per-trial correlation identifiers owned by the adapter."""
        if {"contents", "feUserInputMessageId", "sessionId", "conversationId"} & value.keys():
            raise ValueError("send data cannot override runtime fields")
        return value

    @field_validator("send_headers", "common_headers")
    @classmethod
    def validate_send_headers(cls, value: dict[str, SecretStr]) -> dict[str, SecretStr]:
        """Validate ASCII HTTP headers and preserve the primary token setting."""
        normalized = {}
        for name, secret in value.items():
            text = secret.get_secret_value()
            if (
                not re.fullmatch(r"[!#$%&'*+.^_`|~0-9a-zA-Z-]+", name)
                or name.lower() in {"id-token", "host", "content-length", "transfer-encoding"}
                or not text.strip()
                or not text.isascii()
                or any(ord(char) < 32 or ord(char) == 127 for char in text)
            ):
                raise ValueError("invalid send header")
            normalized[name.lower()] = secret
        return normalized

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        """Require an HTTP origin without credentials, query, or fragment."""
        url = urlsplit(value)
        if url.scheme not in {"http", "https"} or not url.hostname:
            raise ValueError("base URL must be an http(s) origin")
        if url.username or url.password or url.query or url.fragment or url.path not in {"", "/"}:
            raise ValueError("base URL cannot contain credentials, path, query, or fragment")
        return value.rstrip("/")

    def snapshot(self) -> dict:
        """Return serializable connection settings without the token."""
        return self.model_dump(mode="json")
