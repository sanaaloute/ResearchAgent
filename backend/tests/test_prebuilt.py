"""Tests for the prebuilt index path: load/chunk/embed once, reuse later."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from src.config import Settings
from src.retrieval import prebuilt as prebuilt_module
from src.retrieval.engine import build_prebuilt_hybrid_index, get_registry
from src.retrieval.prebuilt import (
    build_prebuilt_index,
    load_prebuilt_index,
    prebuilt_exists,
    save_prebuilt_index,
)
from src.state.models import Chunk


def _fake_embed(texts: list[str]) -> list[list[float]]:
    return [[0.1, 0.2, 0.3] for _ in texts]


@pytest.fixture()
def prebuilt_tmp_dir(tmp_path: Path, monkeypatch) -> Path:
    """Redirect the prebuilt index directory into a tmp path for the test."""
    monkeypatch.setattr(prebuilt_module, "PREBUILT_DIR", tmp_path / "prebuilt")
    return prebuilt_module.PREBUILT_DIR


@pytest.fixture()
def fake_settings(tmp_path: Path) -> Settings:
    return Settings(
        checkpointer_backend="sqlite",
        sqlite_path=str(tmp_path / "checkpoints.sqlite3"),
        output_dir=str(tmp_path / "outputs"),
        reranker_backend="none",
        llm_base_url="http://127.0.0.1:9/v1",
        llm_api_key="test",
        llm_model="test-model",
        embedding_base_url="http://127.0.0.1:9/v1",
        embedding_api_key="test",
        embedding_model="test-embedding",
        postgres_uri="postgresql://test:test@localhost:5432/test",
        milvus_uri="http://localhost:19530",
        chunk_max_chars=200,
    )


def test_build_save_load_round_trip(prebuilt_tmp_dir, fake_settings, docs_dir):
    with patch.object(
        prebuilt_module, "embed_texts", lambda _settings, texts: _fake_embed(texts)
    ):
        index = build_prebuilt_index("materials", fake_settings, [str(docs_dir)])

    assert len(index.documents) == 2
    assert len(index.chunks) > 0
    assert len(index.vectors) == len(index.chunks)
    assert index.metadata["name"] == "materials"

    path = save_prebuilt_index(index)
    assert prebuilt_exists("materials")

    loaded = load_prebuilt_index("materials")
    assert len(loaded.documents) == len(index.documents)
    assert len(loaded.chunks) == len(index.chunks)
    assert loaded.vectors == index.vectors
    assert isinstance(path, Path)


def test_hybrid_index_from_prebuilt_does_not_embed_documents(
    prebuilt_tmp_dir, fake_settings, docs_dir
):
    """A hybrid index built from a prebuilt bundle should only query-embed later."""
    with patch.object(
        prebuilt_module, "embed_texts", lambda _settings, texts: _fake_embed(texts)
    ):
        index = build_prebuilt_index("materials", fake_settings, [str(docs_dir)])
        save_prebuilt_index(index)

    loaded = load_prebuilt_index("materials")
    hybrid = build_prebuilt_hybrid_index(
        loaded.chunks, loaded.vectors, fake_settings
    )
    assert hybrid.vector_enabled is True

    query_embed_calls: list[Any] = []

    def fake_embed_query(settings, query):
        query_embed_calls.append(query)
        return [0.1, 0.2, 0.3]

    with patch("src.retrieval.engine.embed_query", fake_embed_query):
        hits = hybrid.search(fake_settings, "availability")

    assert len(query_embed_calls) == 1
    assert query_embed_calls[0] == "availability"
    assert isinstance(hits[0], Chunk)


def test_registry_falls_back_to_prebuilt_after_restart(
    prebuilt_tmp_dir, fake_settings, docs_dir
):
    """If the in-memory registry is empty but the chunks match a prebuilt index,
    get_or_rebuild should load the prebuilt instead of re-embedding documents."""
    with patch.object(
        prebuilt_module, "embed_texts", lambda _settings, texts: _fake_embed(texts)
    ):
        index = build_prebuilt_index("materials", fake_settings, [str(docs_dir)])
        save_prebuilt_index(index)

    loaded = load_prebuilt_index("materials")
    # registry is empty for this namespace
    registry = get_registry()
    # Simulate a fresh process by using a brand-new namespace.
    hybrid = registry.get_or_rebuild(
        fake_settings, "fresh-thread", loaded.chunks
    )
    assert hybrid.vector_enabled is True
    assert len(hybrid.chunks) == len(loaded.chunks)
