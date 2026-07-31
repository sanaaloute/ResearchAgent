"""Tests for the optional Redis report cache.

These tests do not require a real Redis server; they use a fake Redis client
injected by monkeypatching ``src.storage.cache.Redis``.
"""
from __future__ import annotations

from typing import Any

import pytest

from src.storage.cache import ReportCache


class _FakeRedis:
    """In-memory Redis stand-in with class-level storage so all instances share state."""

    data: dict[str, str] = {}

    @classmethod
    def from_url(cls, url: str, decode_responses: bool = True) -> "_FakeRedis":
        return cls()

    def __init__(self) -> None:
        pass

    def ping(self) -> bool:
        return True

    def get(self, key: str) -> str | None:
        return self.data.get(key)

    def setex(self, key: str, ttl: int, value: str) -> None:
        self.data[key] = value

    def delete(self, key: str) -> None:
        self.data.pop(key, None)


@pytest.fixture()
def fake_redis(monkeypatch) -> _FakeRedis:
    """Patch the module-level Redis class to the fake in-memory client."""
    _FakeRedis.data.clear()
    monkeypatch.setattr("src.storage.cache.Redis", _FakeRedis)
    return _FakeRedis()


@pytest.fixture()
def cached_report() -> dict[str, Any]:
    return {
        "thread_id": "cached-thread",
        "status": "completed",
        "question": "What does Business include?",
        "claims": [
            {
                "type": "fact",
                "statement": "Business includes SAML SSO.",
                "citations": [
                    {
                        "source_id": "DOC-A",
                        "file": "a-product.md",
                        "location": "2. Identity",
                        "excerpt": "Business includes SAML SSO by default in this spec.",
                        "verified": True,
                    }
                ],
            }
        ],
        "limitations": [],
        "execution_trace": [],
    }


def _settings(redis_url: str = "") -> Any:
    """Build a minimal Settings object for cache tests only."""
    from src.config import Settings

    return Settings(
        redis_url=redis_url,
        redis_cache_ttl_seconds=3600,
        checkpointer_backend="sqlite",
        llm_base_url="http://127.0.0.1:9/v1",
        llm_api_key="test",
        llm_model="test-model",
        embedding_base_url="http://127.0.0.1:9/v1",
        embedding_api_key="test",
        embedding_model="test-embedding",
        postgres_uri="postgresql://test:test@localhost:5432/test",
        milvus_uri="http://localhost:19530",
    )


def test_cache_key_is_stable_for_equivalent_inputs():
    """Same question + same document set, expressed differently, hashes to same key."""
    cache = ReportCache(_settings())
    key1 = cache._cache_key("  Does Business include SAML?  ", ["./docs/a.md", "./docs/b.md"])
    key2 = cache._cache_key("does business include saml?", ["docs/a.md", "docs/b.md"])
    assert key1 == key2
    assert key1.startswith("research:report:")


def test_cache_key_changes_with_question_or_documents():
    cache = ReportCache(_settings())
    base = cache._cache_key("q1", ["a.md", "b.md"])
    assert cache._cache_key("q2", ["a.md", "b.md"]) != base
    assert cache._cache_key("q1", ["a.md", "c.md"]) != base


def test_cache_key_scoped_by_workspace_and_model():
    """Tenant + model are part of the key material; None keeps CLI behavior."""
    cache = ReportCache(_settings())
    base = cache._cache_key("q1", ["a.md"], "ws-1", "model-a")
    # Same tenant + model + inputs → same key.
    assert cache._cache_key("q1", ["a.md"], "ws-1", "model-a") == base
    # Different workspace or model → different key (no cross-tenant hits).
    assert cache._cache_key("q1", ["a.md"], "ws-2", "model-a") != base
    assert cache._cache_key("q1", ["a.md"], "ws-1", "model-b") != base
    assert cache._cache_key("q1", ["a.md"], None, "model-a") != base
    # Omitted scope (CLI runs) is stable and distinct from any tenant key.
    assert cache._cache_key("q1", ["a.md"]) == cache._cache_key("q1", ["a.md"])
    assert cache._cache_key("q1", ["a.md"]) != base


def test_cache_no_op_when_redis_url_is_empty():
    """Empty REDIS_URL disables the cache without errors."""
    cache = ReportCache(_settings(""))
    assert cache.get("any question", ["any.md"]) is None
    cache.set("any question", ["any.md"], {"status": "completed"})
    assert cache.get("any question", ["any.md"]) is None


def test_cache_no_op_when_redis_package_missing(monkeypatch):
    """If ``redis`` is not installed, the cache degrades to a no-op."""
    monkeypatch.setattr("src.storage.cache.Redis", None)
    cache = ReportCache(_settings("redis://localhost:6379/0"))
    assert cache.get("q", ["a.md"]) is None
    cache.set("q", ["a.md"], {"status": "completed"})


def test_cache_returns_cached_report(fake_redis, cached_report, test_settings):
    """A Redis hit in start_run bypasses the graph and returns the cached report."""
    from src.runner import start_run

    settings = test_settings.model_copy(
        update={
            "redis_url": "redis://localhost:6379/0",
            "redis_cache_ttl_seconds": 3600,
        }
    )
    question = cached_report["question"]
    documents = ["materials"]

    # Pre-populate the fake Redis with a report for this exact question + docs
    # (key material includes the resolved model id; no workspace for CLI runs).
    cache = ReportCache(settings)
    cache.set(question, documents, cached_report, None, settings.llm_model)

    payload = start_run(
        question=question,
        documents=documents,
        thread_id="cache-hit-1",
        settings=settings,
    )

    assert payload.get("cache_hit") is True
    assert payload["next"] == []
    assert payload["status"] == "completed"
    assert payload["thread_id"] == "cache-hit-1"
    assert payload["state"]["question"] == question
    assert payload["state"]["claims"][0]["citations"][0]["verified"] is True


def test_cache_set_and_get_round_trip(fake_redis):
    """ReportCache.set writes JSON; ReportCache.get reads it back."""
    settings = _settings("redis://localhost:6379/0")
    cache = ReportCache(settings)
    report = {"status": "partial", "claims": []}
    cache.set("q", ["a.md"], report)
    got = cache.get("q", ["a.md"])
    assert got == report


def test_cache_clear_removes_entry(fake_redis):
    cache = ReportCache(_settings("redis://localhost:6379/0"))
    cache.set("q", ["a.md"], {"status": "completed"})
    assert cache.get("q", ["a.md"]) is not None
    cache.clear("q", ["a.md"])
    assert cache.get("q", ["a.md"]) is None


def test_cache_unavailable_server_falls_back_to_no_op(monkeypatch):
    """If Redis ping fails, the cache silently degrades to no-op."""

    class BrokenRedis:
        @classmethod
        def from_url(cls, url: str, decode_responses: bool = True) -> "BrokenRedis":
            return cls()

        def ping(self) -> None:
            raise ConnectionError("redis is down")

    monkeypatch.setattr("src.storage.cache.Redis", BrokenRedis)
    cache = ReportCache(_settings("redis://localhost:6379/0"))
    assert cache.get("q", ["a.md"]) is None
    cache.set("q", ["a.md"], {"status": "completed"})
    assert cache.get("q", ["a.md"]) is None
