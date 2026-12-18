"""Unified file loading, isolation and safe validation of runtime settings."""

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.config_helpers import toml_text
from xeval.cli import app
from xeval.config.agent import ConnectionConfig
from xeval.config.errors import ConfigurationError
from xeval.config.runtime import load_config
from xeval.domain.tasks import BatchOptions, Task


def _configuration() -> dict[str, Any]:
    """Return distinct secret values to detect leakage across runtime sections."""
    return {
        "agent": {
            "adapter": "xagent",
            "base_url": "http://agent.test",
            "auth": {"id_token": "private-agent-token"},
            "send": {"headers": {"x-extra": "private-header"}},
        },
        "evaluation_model": {
            "base_url": "http://model.test/v1",
            "model": "test-model",
            "auth": {"api_key": "private-model-key"},
        },
    }


def test_single_file_credentials_and_snapshots_ignore_environment(tmp_path, monkeypatch):
    path = tmp_path / "xeval.toml"
    path.write_text(toml_text(_configuration()))
    (tmp_path / ".env").write_text("X_AGENT_TOKEN=wrong-token\nJUDGE_API_KEY=wrong-key\n")
    monkeypatch.setenv("X_AGENT_TOKEN", "wrong-process-token")
    monkeypatch.setenv("JUDGE_API_KEY", "wrong-process-key")
    settings = load_config(path)
    assert settings.agent.token.get_secret_value() == "private-agent-token"
    assert settings.evaluation_model.api_key.get_secret_value() == "private-model-key"
    serialized = json.dumps(settings.model_dump(mode="json")) + repr(settings)
    for secret in ("private-agent-token", "private-model-key", "private-header"):
        assert secret not in serialized


def test_optional_evaluation_model_and_unauthenticated_model(tmp_path):
    data = _configuration()
    data["evaluation_model"].pop("auth")
    path = tmp_path / "xeval.toml"
    path.write_text(toml_text(data))
    assert load_config(path).evaluation_model.api_key is None
    data.pop("evaluation_model")
    path.write_text(toml_text(data))
    assert load_config(path).evaluation_model is None


@pytest.mark.parametrize(
    "section,field,value",
    [
        ("agent", "unknown", "private-value"),
        ("agent", "auth", {"id_token": ""}),
        ("agent", "auth", {"id_token": "   "}),
        ("evaluation_model", "timeout", "private-invalid-timeout"),
        ("evaluation_model", "api_key_env", "OLD_KEY"),
        ("evaluation_model", "auth", {"api_key": ""}),
        ("evaluation_model", "auth", {"api_key": "   "}),
        ("evaluation_model", "base_url", "https://user:private-url-secret@model.test"),
    ],
)
def test_invalid_fields_fail_without_disclosing_values(tmp_path, section, field, value):
    data = _configuration()
    data[section][field] = value
    path = tmp_path / "xeval.toml"
    path.write_text(toml_text(data))
    with pytest.raises(ConfigurationError) as caught:
        load_config(path)
    message = str(caught.value)
    assert section + "." + field in message
    assert "private-" not in message


@pytest.mark.parametrize("text", ['secret = "private-incomplete', "[agent]\n[agent]\n"])
def test_malformed_toml_never_echoes_source(tmp_path, text):
    path = tmp_path / "xeval.toml"
    path.write_text(text)
    with pytest.raises(ConfigurationError) as caught:
        load_config(path)
    assert "TOML" in str(caught.value)
    assert "private-incomplete" not in str(caught.value)


def test_default_cli_configuration_uses_working_directory(tmp_path, monkeypatch):
    """Exercise default path resolution without making a real HTTP request."""
    monkeypatch.chdir(tmp_path)
    Path("task.yaml").write_text("id: demo\ninput:\n  turns:\n    - prompt: Test\n")
    Path("xeval.toml").write_text(toml_text(_configuration()))
    captured = []

    async def fake_batch(
        tasks: list[Task],
        options: BatchOptions,
        config: ConnectionConfig,
        output: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Capture settings after CLI resolution and skip remote execution."""
        captured.append(config)
        return {"trials": []}

    monkeypatch.setattr("xeval.cli.evaluation.run_evaluation", fake_batch)
    result = CliRunner().invoke(app, ["run", "--task", "task.yaml", "--json"])
    assert result.exit_code == 0, result.output
    assert captured[0].token.get_secret_value() == "private-agent-token"


@pytest.mark.parametrize("flag", ["--connection", "--judge", "--env-file"])
def test_removed_config_flags_are_not_silently_accepted(flag):
    result = CliRunner().invoke(app, ["run", "--task", "task.yaml", flag, "old.yaml"])
    assert result.exit_code == 2
    assert "No such option" in result.output


def test_model_headers_load_from_toml_without_leaking_values(tmp_path):
    data = _configuration()
    data["evaluation_model"]["headers"] = {"X-Workspace-ID": "private-workspace"}
    path = tmp_path / "xeval.toml"
    path.write_text(toml_text(data))
    settings = load_config(path)
    assert settings.evaluation_model.headers["x-workspace-id"].get_secret_value() == (
        "private-workspace"
    )
    assert "private-workspace" not in str(settings.model_dump()) + repr(settings)


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "override"},
        {"Content-Length": "1"},
        {"Transfer-Encoding": "chunked"},
        {"Bad Name": "value"},
        {"X-Test": "private-secret\r\nInjected: true"},
        {"X-Test": ""},
        {"X-Test": "中文"},
        {"X-Test": 123},
        {"X-Test": "first", "x-test": "second"},
    ],
)
def test_invalid_model_headers_fail_before_execution(tmp_path, headers):
    data = _configuration()
    data["evaluation_model"]["headers"] = headers
    path = tmp_path / "xeval.toml"
    path.write_text(toml_text(data))
    with pytest.raises(ConfigurationError) as caught:
        load_config(path)
    assert "evaluation_model.headers" in str(caught.value)
    assert "private-secret" not in str(caught.value)


@pytest.mark.parametrize("verify_tls", [True, False])
def test_evaluation_model_tls_verification_loads_from_toml(tmp_path, verify_tls):
    data = _configuration()
    data["evaluation_model"]["verify_tls"] = verify_tls
    path = tmp_path / "xeval.toml"
    path.write_text(toml_text(data))
    settings = load_config(path)
    assert settings.evaluation_model.verify_tls is verify_tls
    assert settings.agent.verify_tls is True
    assert settings.evaluation_model.snapshot()["verify_tls"] is verify_tls


@pytest.mark.parametrize("value", ["false", 0, 1])
def test_evaluation_model_tls_verification_requires_a_boolean(tmp_path, value):
    data = _configuration()
    data["evaluation_model"]["verify_tls"] = value
    path = tmp_path / "xeval.toml"
    path.write_text(toml_text(data))
    with pytest.raises(ConfigurationError, match="evaluation_model.verify_tls"):
        load_config(path)
