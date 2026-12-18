"""Connection profile validation and explicit secret resolution contracts."""

import json
from pathlib import Path

import pytest
from pydantic import JsonValue

from tests.config_helpers import toml_text
from xeval.config.connection import AgentOptions
from xeval.config.errors import ConfigurationError
from xeval.config.runtime import load_config


def profile_files(tmp_path: Path, **overrides: JsonValue) -> Path:
    """Create one isolated TOML file without reading process credentials."""
    value = {
        "adapter": "xagent-workstation",
        "base_url": "https://example.test",
        "auth": {"id_token": "primary-secret"},
        **overrides,
    }
    profile = tmp_path / "xeval.toml"
    profile.write_text(toml_text({"agent": value}))
    return profile


def test_profile_defaults_and_header_scopes(tmp_path):
    path = profile_files(
        tmp_path,
        http={"headers": {"X-Custom": "common"}},
        send={"headers": {"x-custom": "message", "oac-id-token": "secondary-secret"}},
    )
    config = load_config(path).agent
    assert config.base_url == "https://example.test"
    assert config.session_url is None
    assert config.send_messages_url.endswith("/service_api/api/v1/workstationMng/sendMessages")
    assert config.common_headers["x-custom"].get_secret_value() == "common"
    assert config.send_headers["x-custom"].get_secret_value() == "message"
    assert config.origin == "x-web-workstation"
    snapshot = json.dumps(config.snapshot())
    assert "primary-secret" not in snapshot
    assert "secondary-secret" not in snapshot
    assert config.send_data == {
        "memoryLevel": "disabledPrefetch",
        "sessionParams": {"memoryLevel": "disabledPrefetch", "knowledgeBaseNames": []},
        "useSelectedBranch": False,
        "skillNames": [],
        "attachments": [],
    }


def test_options_map_to_wire_fields_and_keep_runtime_fields_out():
    options = AgentOptions(
        memory_level="enable",
        reasoning_effort="on",
        approval_policy="manual",
        knowledge_base={"names": ["policy"], "retrieval_strategy": "smart"},
        project_id="p",
        project_name="demo",
        use_selected_branch=True,
        scene="skillDevelop",
        skill_names=["review"],
        agent_config={"id": "default"},
        feature_switches={"X_QUICK_AGENT": "true"},
    )
    data = options.wire_data()
    assert data["sessionParams"] == {
        "memoryLevel": "enable",
        "knowledgeBaseNames": ["policy"],
        "knowledgeBaseRetrievalStrategy": "smart",
        "xReasoningEffort": "on",
        "approvalPolicy": "manual",
    }
    assert data["memoryLevel"] == "enable"
    assert data["projectId"] == "p"
    assert data["projectName"] == "demo"
    assert data["useSelectedBranch"] is True
    assert data["scene"] == "skillDevelop"
    assert data["skillNames"] == ["review"]
    assert data["agentConfig"] == {"id": "default"}
    assert data["featureSwitches"] == {"X_QUICK_AGENT": "true"}
    assert not {"contents", "sessionId", "conversationId", "feUserInputMessageId"} & data.keys()
    data["skillNames"].append("other")
    assert options.skill_names == ["review"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"options": {"sessionId": "fixed"}},
        {"options": {"memory_level": "typo"}},
        {"options": {"approval_policy": "typo"}},
        {"options": {"knowledge_base": {"names": "not-array"}}},
        {"options": {"unknown": True}},
        {"send": {"headers": {"oac-id-token": ""}}},
        {"send": {"headers": {"id-token": "override"}}},
        {"send": {"path": "//other-host/send"}},
        {"events": {"path": "/no-session-placeholder"}},
        {"session": {"path": "/allocate"}},
    ],
)
def test_invalid_profile_fails_without_echoing_credentials(tmp_path, overrides):
    path = profile_files(tmp_path, **overrides)
    with pytest.raises(ConfigurationError) as error:
        load_config(path).agent
    assert "primary-secret" not in str(error.value)


@pytest.mark.parametrize("name", ["xeval", "testlab", "workstation"])
def test_shipped_profiles_load_with_only_credentials(name):
    config = load_config(Path("config") / (name + ".example.toml")).agent
    assert config.adapter == ("xagent-workstation" if name == "workstation" else "xagent")


@pytest.mark.parametrize("enabled", [True, False])
def test_transport_settings_come_from_toml_only(tmp_path, enabled, monkeypatch):
    monkeypatch.setenv("TOKEN", "wrong-process-secret")
    path = profile_files(tmp_path, http={"use_environment_proxy": enabled, "verify_tls": enabled})
    config = load_config(path).agent
    assert config.use_environment_proxy is enabled
    assert config.verify_tls is enabled
    assert config.token.get_secret_value() == "primary-secret"
    assert "primary-secret" not in repr(config)


@pytest.mark.parametrize(
    "overrides",
    [
        {"base_url": "https://user:secret@host"},
        {"http": {"use_environment_proxy": "true"}},
        {"send": {"headers": {"x-test": 1}}},
        {"send": {"headers": {"x-test": "bad\r\nvalue"}}},
        {"send": {"headers": {"host": "override"}}},
    ],
)
def test_profile_rejects_invalid_transport_and_headers(tmp_path, overrides):
    path = profile_files(tmp_path, **overrides)
    with pytest.raises(ConfigurationError) as error:
        load_config(path).agent
    assert "secret@" not in str(error.value)


def test_missing_credential_reports_field_without_values(tmp_path):
    path = profile_files(tmp_path, auth={"id_token": ""})
    with pytest.raises(ConfigurationError) as error:
        load_config(path)
    assert "agent.auth.id_token" in str(error.value)
    assert "primary-secret" not in str(error.value)


def test_invalid_option_reports_field_and_allowed_values_without_input(tmp_path):
    path = profile_files(tmp_path, options={"memory_level": "private-invalid-value"})
    with pytest.raises(ConfigurationError) as error:
        load_config(path).agent
    message = str(error.value)
    assert "options.memory_level" in message
    assert "private-invalid-value" not in message


def test_malformed_toml_reports_path_without_source_excerpt(tmp_path):
    path = profile_files(tmp_path)
    path.write_text('secret = "private-invalid-value\n')
    with pytest.raises(ConfigurationError) as error:
        load_config(path).agent
    message = str(error.value)
    assert str(path) in message
    assert "TOML" in message
    assert "private-invalid-value" not in message


def test_missing_file_error_identifies_the_file(tmp_path):
    path = tmp_path / "missing.toml"
    with pytest.raises(ConfigurationError) as error:
        load_config(path)
    assert str(path) in str(error.value)


def test_invalid_resolved_header_identifies_profile_field_without_value(tmp_path):
    path = profile_files(tmp_path, send={"headers": {"x-test": "sensitive-header-value\r\nvalue"}})
    with pytest.raises(ConfigurationError) as error:
        load_config(path).agent
    assert "send.headers" in str(error.value)
    assert "sensitive-header-value" not in str(error.value)
