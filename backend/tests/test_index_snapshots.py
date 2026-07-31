"""Cross-worker index snapshots: BM25 snapshot round-trip, Milvus collection
reuse, and build-lock coordination — all with in-memory doubles (no Redis, no
Milvus server, no network embeddings).
"""
from __future__ import annotations

import pytest

from src.retrieval import engine
from src.retrieval.bm25 import BM25Index
from src.retrieval.engine import IndexRegistry, build_index
from src.retrieval.snapshot import dump_bm25_snapshot
from src.state.models import Chunk
from src.textutil import tokenize
from tests.fakes import FakeMilvusClient


def _chunks(texts: list[str], prefix: str = "c") -> list[Chunk]:
    return [
        Chunk(
            chunk_id=f"{prefix}{i}",
            source_id="DOC-T",
            file="t.md",
            heading_path="# T",
            text=t,
            start=0,
            end=len(t),
        )
        for i, t in enumerate(texts)
    ]


class DictSnapshotStore:
    """Dict-based SnapshotStore double (tests only)."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self.locks: set[str] = set()
        self.allow_lock = True
        self.acquire_calls = 0
        self.release_calls = 0

    def load(self, namespace: str) -> bytes | None:
        return self.data.get(namespace)

    def save(self, namespace: str, payload: bytes) -> None:
        self.data[namespace] = payload

    def acquire_lock(self, namespace: str, ttl_seconds: int) -> bool:
        self.acquire_calls += 1
        if not self.allow_lock or namespace in self.locks:
            return False
        self.locks.add(namespace)
        return True

    def release_lock(self, namespace: str) -> None:
        self.release_calls += 1
        self.locks.discard(namespace)


@pytest.fixture()
def shared_milvus():
    FakeMilvusClient.reset()
    yield FakeMilvusClient
    FakeMilvusClient.reset()


def _fake_embed(calls: dict):
    def embed(settings, texts):
        calls["n"] += 1
        return [[float(len(t)), 1.0, 0.5] for t in texts]

    return embed


# ---------------------------------------------------------------------------
# BM25 snapshot leg
# ---------------------------------------------------------------------------
def test_bm25_snapshot_roundtrip_skips_tokenizing(test_settings, monkeypatch):
    chunks = _chunks(["alpha beta gamma", "delta epsilon"])
    store = DictSnapshotStore()

    first = build_index(test_settings, chunks, "ws-t-1", snapshot_store=store)
    assert store.load("ws-t-1"), "snapshot persisted after build"
    assert first.bm25.chunks == chunks

    # A second worker restores the snapshot; re-tokenizing would blow up.
    def _no_tokenize(text):  # pragma: no cover - must not be called
        raise AssertionError("re-tokenized despite snapshot hit")

    monkeypatch.setattr("src.retrieval.bm25.tokenize", _no_tokenize)
    second = build_index(test_settings, chunks, "ws-t-1", snapshot_store=store)
    assert second.bm25.tokens == [tokenize(c.text) for c in chunks]


def test_bm25_snapshot_mismatch_rebuilds(test_settings):
    store = DictSnapshotStore()
    build_index(test_settings, _chunks(["alpha"]), "ws-t-2", snapshot_store=store)

    other = _chunks(["completely different corpus"], prefix="x")
    index = build_index(test_settings, other, "ws-t-2", snapshot_store=store)
    assert index.bm25.tokens == [tokenize(c.text) for c in other]
    # The stale snapshot was replaced with the new corpus.
    restored = store.load("ws-t-2")
    assert restored == dump_bm25_snapshot(index.bm25)


def test_corrupt_snapshot_is_a_miss(test_settings):
    store = DictSnapshotStore()
    store.data["ws-t-3"] = b"not-a-pickle"
    chunks = _chunks(["alpha beta"])
    index = build_index(test_settings, chunks, "ws-t-3", snapshot_store=store)
    assert index.bm25.tokens == [tokenize(c.text) for c in chunks]


# ---------------------------------------------------------------------------
# Milvus collection reuse leg
# ---------------------------------------------------------------------------
def test_milvus_collection_reused_when_count_matches(
    test_settings, monkeypatch, shared_milvus
):
    calls = {"n": 0}
    monkeypatch.setattr("src.retrieval.engine.embed_texts", _fake_embed(calls))
    chunks = _chunks(["alpha beta", "gamma delta"])

    first = build_index(test_settings, chunks, "ws-t-reuse")
    assert first.vector_enabled and calls["n"] == 1
    assert first.vector_store.reused is False

    # Second worker, same namespace + corpus: attach, no re-embed.
    second = build_index(test_settings, chunks, "ws-t-reuse")
    assert second.vector_enabled and calls["n"] == 1, "no re-embedding on reuse"
    assert second.vector_store.reused is True
    assert second.vector_store.search([10.0, 1.0, 0.5], 2), "reused store searches"


def test_milvus_count_mismatch_drops_and_recreates(
    test_settings, monkeypatch, shared_milvus
):
    calls = {"n": 0}
    monkeypatch.setattr("src.retrieval.engine.embed_texts", _fake_embed(calls))
    chunks = _chunks(["alpha beta", "gamma delta"])
    build_index(test_settings, chunks, "ws-t-mismatch")

    bigger = chunks + _chunks(["one more chunk"], prefix="z")
    third = build_index(test_settings, bigger, "ws-t-mismatch")
    assert calls["n"] == 2, "stale collection re-embedded"
    assert third.vector_store.reused is False
    assert third.vector_store._row_count() == len(bigger)


# ---------------------------------------------------------------------------
# Build-lock coordination
# ---------------------------------------------------------------------------
def test_lock_winner_builds_and_releases(test_settings):
    store = DictSnapshotStore()
    registry = IndexRegistry()
    chunks = _chunks(["alpha beta"])
    index = registry.get_or_rebuild(
        test_settings, "ws-t-lock", chunks, snapshot_store=store
    )
    assert store.acquire_calls == 1 and store.release_calls == 1
    assert store.load("ws-t-lock"), "winner refreshed the snapshot"
    assert registry.get("ws-t-lock") is index


def test_lock_loser_reuses_shared_artifacts(
    test_settings, monkeypatch, shared_milvus
):
    calls = {"n": 0}
    monkeypatch.setattr("src.retrieval.engine.embed_texts", _fake_embed(calls))
    monkeypatch.setattr(engine, "LOCK_POLL_INTERVAL_SECONDS", 0.001)
    chunks = _chunks(["alpha beta", "gamma delta"])
    store = DictSnapshotStore()
    build_index(test_settings, chunks, "ws-t-race", snapshot_store=store)
    assert calls["n"] == 1

    # Loser: lock held by someone else, but artifacts are already there.
    store.allow_lock = False
    registry = IndexRegistry()
    index = registry.get_or_rebuild(
        test_settings, "ws-t-race", chunks, snapshot_store=store
    )
    assert calls["n"] == 1, "loser reused the shared index without re-embedding"
    assert index.vector_enabled and index.vector_store.reused is True


def test_lock_loser_times_out_and_builds_anyway(test_settings, monkeypatch):
    monkeypatch.setattr(engine, "LOCK_WAIT_SECONDS", 0.01)
    monkeypatch.setattr(engine, "LOCK_POLL_INTERVAL_SECONDS", 0.001)
    store = DictSnapshotStore()
    store.allow_lock = False  # lock never granted, artifacts never appear
    registry = IndexRegistry()
    chunks = _chunks(["alpha beta"])
    index = registry.get_or_rebuild(
        test_settings, "ws-t-slow", chunks, snapshot_store=store
    )
    # Availability first: the loser built without the lock.
    assert isinstance(index.bm25, BM25Index)
    assert store.release_calls == 0, "a lock never acquired is never released"
