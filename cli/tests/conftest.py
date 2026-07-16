"""Shared fixtures for xsimon CLI tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from xsimon.client import LlamaClient
from xsimon.config import Config, ModelConfig

# Ensure tests/ is importable as a plain module path for helpers.
_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))


@pytest.fixture
def base_url(httpserver) -> str:
    return f"http://{httpserver.host}:{httpserver.port}/v1"


@pytest.fixture
def model_config(base_url: str) -> ModelConfig:
    return ModelConfig(
        base_url=base_url,
        api_key="test-key",
        model="",
        max_retries=2,
        request_timeout_seconds=5.0,
    )


@pytest.fixture
def config(model_config: ModelConfig) -> Config:
    return Config(model=model_config)


@pytest.fixture
def client(config: Config):
    c = LlamaClient(config)
    yield c
    c.close()
