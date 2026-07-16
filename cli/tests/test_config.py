"""Configuration precedence and validation tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from xsimon.config import (
    DEFAULT_BASE_URL,
    DEFAULT_MAX_OUTPUT_TOKENS,
    DEFAULT_MAX_RETRIES,
    DEFAULT_TEMPERATURE,
    find_workspace,
    health_url,
    load_config,
    models_url,
    props_url,
    server_root_url,
)
from xsimon.errors import ConfigError


def test_defaults():
    cfg = load_config(cwd=Path("/tmp"), user_config_path=Path("/nonexistent/config.toml"))
    assert cfg.model.base_url == DEFAULT_BASE_URL
    assert cfg.model.api_key == "local"
    assert cfg.model.model == ""
    assert cfg.model.context_window == 8192
    assert cfg.model.max_output_tokens == DEFAULT_MAX_OUTPUT_TOKENS
    assert cfg.model.temperature == DEFAULT_TEMPERATURE
    assert cfg.model.request_timeout_seconds == 120
    assert cfg.model.max_retries == DEFAULT_MAX_RETRIES


def test_environment_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("XSIMON_BASE_URL", "http://env.example:9000/v1")
    monkeypatch.setenv("XSIMON_MODEL", "env-model")
    monkeypatch.setenv("XSIMON_TEMPERATURE", "0.5")
    monkeypatch.setenv("XSIMON_MAX_RETRIES", "1")
    cfg = load_config(
        cwd=tmp_path,
        user_config_path=tmp_path / "no-user.toml",
        env=os.environ,
    )
    assert cfg.model.base_url == "http://env.example:9000/v1"
    assert cfg.model.model == "env-model"
    assert cfg.model.temperature == 0.5
    assert cfg.model.max_retries == 1


def test_workspace_config(tmp_path: Path):
    (tmp_path / ".xsimon.toml").write_text(
        """
[model]
base_url = "http://workspace:8000/v1"
model = "ws-model"
max_output_tokens = 256
""",
        encoding="utf-8",
    )
    cfg = load_config(
        workspace=tmp_path,
        user_config_path=tmp_path / "missing.toml",
        env={},
    )
    assert cfg.model.base_url == "http://workspace:8000/v1"
    assert cfg.model.model == "ws-model"
    assert cfg.model.max_output_tokens == 256
    assert cfg.workspace == tmp_path


def test_user_config(tmp_path: Path):
    user = tmp_path / "user.toml"
    user.write_text(
        """
[model]
api_key = "user-key"
temperature = 0.2
""",
        encoding="utf-8",
    )
    cfg = load_config(cwd=tmp_path, user_config_path=user, env={})
    assert cfg.model.api_key == "user-key"
    assert cfg.model.temperature == 0.2
    assert cfg.model.base_url == DEFAULT_BASE_URL


def test_cli_overrides_win(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / ".xsimon.toml").write_text(
        '[model]\nbase_url = "http://workspace:1/v1"\nmodel = "ws"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("XSIMON_BASE_URL", "http://env:2/v1")
    monkeypatch.setenv("XSIMON_MODEL", "env-model")
    cfg = load_config(
        cli_overrides={"base_url": "http://cli:3/v1", "model": "cli-model"},
        workspace=tmp_path,
        user_config_path=tmp_path / "missing.toml",
        env=os.environ,
    )
    assert cfg.model.base_url == "http://cli:3/v1"
    assert cfg.model.model == "cli-model"


def test_precedence_order(tmp_path: Path):
    user = tmp_path / "user.toml"
    user.write_text('[model]\nmodel = "user"\ntemperature = 0.1\n', encoding="utf-8")
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".xsimon.toml").write_text(
        '[model]\nmodel = "workspace"\ntemperature = 0.2\n',
        encoding="utf-8",
    )
    env = {"XSIMON_MODEL": "env", "XSIMON_TEMPERATURE": "0.3"}
    cfg = load_config(
        cli_overrides={"temperature": 0.9},
        workspace=ws,
        user_config_path=user,
        env=env,
    )
    assert cfg.model.model == "env"  # env > workspace > user
    assert cfg.model.temperature == 0.9  # cli highest


def test_invalid_configuration(tmp_path: Path):
    (tmp_path / ".xsimon.toml").write_text(
        '[model]\ntemperature = 9.0\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="temperature"):
        load_config(
            workspace=tmp_path,
            user_config_path=tmp_path / "missing.toml",
            env={},
        )


def test_invalid_toml(tmp_path: Path):
    bad = tmp_path / "bad.toml"
    bad.write_text("[[[not valid", encoding="utf-8")
    with pytest.raises(ConfigError, match="Invalid TOML"):
        load_config(cwd=tmp_path, user_config_path=bad, env={})


def test_unknown_model_key(tmp_path: Path):
    (tmp_path / ".xsimon.toml").write_text(
        '[model]\nnot_a_real_key = 1\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="Unknown model config key"):
        load_config(
            workspace=tmp_path,
            user_config_path=tmp_path / "missing.toml",
            env={},
        )


def test_workspace_resolution_finds_xsimon_toml(tmp_path: Path):
    root = tmp_path / "project"
    nested = root / "a" / "b"
    nested.mkdir(parents=True)
    (root / ".xsimon.toml").write_text('[model]\nmodel = "found"\n', encoding="utf-8")
    found = find_workspace(nested)
    assert found == root.resolve()


def test_workspace_resolution_finds_git(tmp_path: Path):
    root = tmp_path / "repo"
    nested = root / "src"
    nested.mkdir(parents=True)
    (root / ".git").mkdir()
    assert find_workspace(nested) == root.resolve()


def test_url_derivation():
    base = "http://localhost:8000/v1"
    assert server_root_url(base) == "http://localhost:8000"
    assert health_url(base) == "http://localhost:8000/health"
    assert props_url(base) == "http://localhost:8000/props"
    assert models_url(base) == "http://localhost:8000/v1/models"
    assert models_url("http://localhost:8000/v1/") == "http://localhost:8000/v1/models"


def test_invalid_max_retries_env():
    with pytest.raises(ConfigError):
        load_config(
            env={"XSIMON_MAX_RETRIES": "nope"},
            user_config_path=Path("/nonexistent"),
            cwd=Path("/tmp"),
        )
