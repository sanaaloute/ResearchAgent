"""Tests for LangSmith configuration and environment mirroring."""
from __future__ import annotations

import os

import pytest

from src.config import Settings, apply_langsmith_env


def _required() -> dict:
    """Required non-LangSmith fields for constructing Settings in tests."""
    return {
        "llm_base_url": "http://127.0.0.1:9/v1",
        "llm_api_key": "test",
        "llm_model": "test-model",
        "embedding_base_url": "http://127.0.0.1:9/v1",
        "embedding_api_key": "test",
        "embedding_model": "test-embedding",
        "postgres_uri": "postgresql://test:test@localhost:5432/test",
        "milvus_uri": "http://localhost:19530",
    }


def test_settings_exposes_langsmith_fields():
    settings = Settings(
        **_required(),
        langsmith_api_key="test-key",
        langsmith_project="test-project",
        langsmith_endpoint="https://test.langsmith.example",
        langsmith_tracing=False,
    )
    assert settings.langsmith_api_key == "test-key"
    assert settings.langsmith_project == "test-project"
    assert settings.langsmith_endpoint == "https://test.langsmith.example"
    assert settings.langsmith_tracing is False


def test_langsmith_env_is_set_when_key_present(monkeypatch):
    """apply_langsmith_env mirrors settings into the env vars LangChain reads."""
    monkeypatch.delenv("LANGCHAIN_TRACING_V2", raising=False)
    monkeypatch.delenv("LANGCHAIN_API_KEY", raising=False)
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.delenv("LANGCHAIN_PROJECT", raising=False)
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    monkeypatch.delenv("LANGCHAIN_ENDPOINT", raising=False)
    monkeypatch.delenv("LANGSMITH_ENDPOINT", raising=False)

    settings = Settings(
        **_required(),
        langsmith_api_key="ls-test-key",
        langsmith_project="my-project",
        langsmith_endpoint="https://custom.langsmith.example",
        langsmith_tracing=True,
    )
    apply_langsmith_env(settings)

    assert os.environ["LANGCHAIN_TRACING_V2"] == "true"
    assert os.environ["LANGCHAIN_API_KEY"] == "ls-test-key"
    assert os.environ["LANGSMITH_API_KEY"] == "ls-test-key"
    assert os.environ["LANGCHAIN_PROJECT"] == "my-project"
    assert os.environ["LANGSMITH_PROJECT"] == "my-project"
    assert os.environ["LANGCHAIN_ENDPOINT"] == "https://custom.langsmith.example"
    assert os.environ["LANGSMITH_ENDPOINT"] == "https://custom.langsmith.example"


def test_langsmith_tracing_disabled_when_setting_false(monkeypatch):
    monkeypatch.delenv("LANGCHAIN_TRACING_V2", raising=False)

    settings = Settings(
        **_required(),
        langsmith_api_key="ls-test-key",
        langsmith_tracing=False,
    )
    apply_langsmith_env(settings)

    assert "LANGCHAIN_TRACING_V2" not in os.environ
    assert os.environ["LANGSMITH_API_KEY"] == "ls-test-key"


def test_langsmith_env_is_skipped_without_api_key(monkeypatch):
    """No env vars are written when the API key is empty."""
    monkeypatch.delenv("LANGCHAIN_TRACING_V2", raising=False)
    monkeypatch.delenv("LANGCHAIN_API_KEY", raising=False)

    settings = Settings(**_required(), langsmith_api_key="", langsmith_tracing=True)
    apply_langsmith_env(settings)

    assert "LANGCHAIN_TRACING_V2" not in os.environ
    assert "LANGCHAIN_API_KEY" not in os.environ


def test_langsmith_package_is_importable():
    """The langsmith package is listed in requirements and importable."""
    langsmith = pytest.importorskip("langsmith")
    assert hasattr(langsmith, "Client")
