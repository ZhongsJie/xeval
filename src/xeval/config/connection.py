"""Validate Agent configuration and map user options to wire parameters."""

from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator

from xeval.config.agent import ConnectionConfig
from xeval.config.errors import ConfigurationError
from xeval.domain.base import StrictModel


class KnowledgeBase(StrictModel):
    """Knowledge selection and optional retrieval strategy for new sessions."""

    names: list[str] = Field(default_factory=list)
    retrieval_strategy: str | None = Field(default=None, min_length=1)


class AgentOptions(StrictModel):
    """Typed user-input options; omitted optional values stay absent on the wire."""

    memory_level: Literal["enable", "disabledPrefetch"] = "disabledPrefetch"
    reasoning_effort: str | None = Field(default=None, min_length=1)
    approval_policy: Literal["manual", "auto-execute", "full-access"] | None = None
    knowledge_base: KnowledgeBase = Field(default_factory=KnowledgeBase)
    project_id: str | None = None
    project_name: str | None = None
    use_selected_branch: bool = False
    scene: str | None = None
    skill_names: list[str] = Field(default_factory=list)
    agent_config: dict | None = None
    feature_switches: dict[str, str | bool] | None = None

    def wire_data(self) -> dict:
        """Build fresh input data with one memory setting mirrored in both locations."""
        params = {
            "memoryLevel": self.memory_level,
            "knowledgeBaseNames": self.knowledge_base.names.copy(),
        }
        for key, value in (
            ("xReasoningEffort", self.reasoning_effort),
            ("approvalPolicy", self.approval_policy),
            ("knowledgeBaseRetrievalStrategy", self.knowledge_base.retrieval_strategy),
        ):
            if value is not None:
                params[key] = value
        data = {
            "memoryLevel": self.memory_level,
            "sessionParams": params,
            "useSelectedBranch": self.use_selected_branch,
            "skillNames": self.skill_names.copy(),
            "attachments": [],
        }
        for name, key in (
            ("project_id", "projectId"),
            ("project_name", "projectName"),
            ("scene", "scene"),
            ("agent_config", "agentConfig"),
            ("feature_switches", "featureSwitches"),
        ):
            value = getattr(self, name)
            if value is not None:
                data[key] = value
        return data


class Auth(StrictModel):
    """The primary Agent authentication token stored in the TOML file."""

    id_token: SecretStr = Field(min_length=1, repr=False, exclude=True)

    @field_validator("id_token")
    @classmethod
    def validate_id_token(cls, value: SecretStr) -> SecretStr:
        """Require a nonblank ASCII token suitable for an HTTP header."""
        token = value.get_secret_value()
        if not token.strip() or not token.isascii() or any(ord(char) < 32 for char in token):
            raise ValueError("invalid authentication token")
        return value


class HttpSettings(StrictModel):
    """Transport settings and common headers applied to every endpoint."""

    verify_tls: bool = True
    use_environment_proxy: bool = False
    headers: dict[str, SecretStr] = Field(default_factory=dict, repr=False, exclude=True)


class SendSettings(StrictModel):
    """Optional message path, origin and headers overriding common header values."""

    path: str | None = None
    origin: str | None = Field(default=None, min_length=1)
    headers: dict[str, SecretStr] = Field(default_factory=dict, repr=False, exclude=True)


class EventSettings(StrictModel):
    """Optional event path containing one runtime session placeholder."""

    path: str | None = None


class SessionSettings(StrictModel):
    """Optional allocation path for adapters that create sessions before sending."""

    path: str | None = None


class ConnectionProfile(StrictModel):
    """A strict Agent section with adapter-specific protocol defaults."""

    adapter: Literal["xagent", "xagent-workstation"]
    base_url: str
    auth: Auth
    http: HttpSettings = Field(default_factory=HttpSettings)
    send: SendSettings = Field(default_factory=SendSettings)
    events: EventSettings = Field(default_factory=EventSettings)
    session: SessionSettings = Field(default_factory=SessionSettings)
    options: AgentOptions = Field(default_factory=AgentOptions)
    tool_aliases: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_paths(self) -> "ConnectionProfile":
        """Reject ambiguous path overrides and unused workstation allocation paths."""
        for field, path in (
            ("send.path", self.send.path),
            ("events.path", self.events.path),
            ("session.path", self.session.path),
        ):
            if path is not None:
                parsed = urlsplit(path)
                if (
                    not path.startswith("/")
                    or path.startswith("//")
                    or parsed.query
                    or parsed.fragment
                ):
                    raise ValueError(
                        f"{field}: expected an absolute path without query or fragment"
                    )
        for field, path in (("send.path", self.send.path), ("session.path", self.session.path)):
            if path is not None and any(char in path for char in "{}"):
                raise ValueError(f"{field}: only events.path may contain session placeholders")
        if self.adapter == "xagent-workstation" and self.session.path is not None:
            raise ValueError(
                "session.path: workstation sessions are created by sendMessages; omit this field"
            )
        return self


def _profile_validation_error(path: Path, error: ValidationError) -> ConfigurationError:
    """Describe invalid fields without including supplied values or error context."""
    aliases = {
        "send_headers": "send.headers",
        "common_headers": "http.headers",
        "session_url": "session.path",
        "send_messages_url": "send.path",
        "stream_events_url": "events.path",
        "send_data": "options",
        "verify_tls": "http.verify_tls",
        "use_environment_proxy": "http.use_environment_proxy",
        "origin": "send.origin",
        "token": "auth.id_token",
    }
    details = []
    for item in error.errors(include_input=False, include_context=False, include_url=False):
        location = list(item["loc"])
        if location:
            location[0] = aliases.get(location[0], location[0])
        field = ".".join(map(str, location)) or "profile"
        details.append(f"agent.{field}")
    return ConfigurationError(f"Invalid connection profile {path}: " + "; ".join(details))


def resolve_connection(profile: ConnectionProfile, path: Path) -> ConnectionConfig:
    """Map validated Agent settings to endpoints and secret-safe adapter settings.

    No files, environment variables or remote services are read here.
    Invalid resolved endpoint/header fields raise ConfigurationError.
    """
    workstation = profile.adapter == "xagent-workstation"
    base = profile.base_url.rstrip("/")
    prefix = "/service_api/api/v1/workstationMng" if workstation else "/v1/agent/chat"
    stream_prefix = "/stream_events_api/api/v1/workstationMng" if workstation else prefix
    try:
        return ConnectionConfig(
            base_url=base,
            token=profile.auth.id_token,
            verify_tls=profile.http.verify_tls,
            use_environment_proxy=profile.http.use_environment_proxy,
            adapter=profile.adapter,
            session_url=None
            if workstation
            else base + (profile.session.path or prefix + "/sessionId"),
            send_messages_url=base + (profile.send.path or prefix + "/sendMessages"),
            stream_events_url=base
            + (profile.events.path or stream_prefix + "/sessions/{sessionId}/streamEvents"),
            origin=profile.send.origin or ("x-web-workstation" if workstation else "xeval"),
            common_headers=profile.http.headers,
            send_headers=profile.send.headers,
            send_data=profile.options.wire_data(),
            tool_aliases=profile.tool_aliases,
        )
    except ValidationError as exc:
        raise _profile_validation_error(path, exc) from None
