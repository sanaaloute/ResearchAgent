"""Vector index backend: Milvus (the only supported vector database).

The backend implements the ``VectorStore`` protocol.  Embeddings come from
the configured OpenAI-compatible endpoint; if embeddings or Milvus are
unavailable the caller degrades to BM25-only retrieval and records a
limitation (never a silent fake).
"""
from __future__ import annotations

import re
from typing import Protocol

import numpy as np
from langchain_openai import OpenAIEmbeddings

from ..config import Settings
from ..logging_config import get_logger
from ..state.models import Chunk

log = get_logger("retrieval.vector")


class VectorStoreError(RuntimeError):
    pass


class VectorStore(Protocol):
    def upsert(self, chunks: list[Chunk], vectors: list[list[float]]) -> None: ...
    def search(self, query_vector: list[float], top_k: int) -> list[str]: ...
    def close(self) -> None: ...


def embed_texts(settings: Settings, texts: list[str]) -> list[list[float]]:
    """Embed texts via the configured OpenAI-compatible endpoint."""
    try:
        client = OpenAIEmbeddings(
            base_url=settings.embedding_base_url,
            api_key=settings.embedding_api_key,
            model=settings.embedding_model,
            check_embedding_ctx_length=False,
            timeout=settings.llm_timeout_seconds,
        )
        return client.embed_documents(texts)
    except Exception as exc:  # provider errors vary; surface uniformly
        raise VectorStoreError(f"embedding request failed: {exc}") from exc


def embed_query(settings: Settings, query: str) -> list[float]:
    return embed_texts(settings, [query])[0]


# ---------------------------------------------------------------------------
# Milvus backend
# ---------------------------------------------------------------------------
class MilvusVectorStore:
    """Real Milvus collection holding chunk vectors for one run.

    Collections are shared across workers by namespace.  When the collection
    already exists with exactly ``expected_count`` rows, it is attached
    as-is (``reused`` is set, no drop, no re-embed); a count mismatch means
    stale content and triggers drop + recreate.  Without ``expected_count``
    the historical behavior is kept (drop + recreate).
    """

    def __init__(
        self, settings: Settings, namespace: str, expected_count: int | None = None
    ) -> None:
        try:
            from pymilvus import MilvusClient
        except ImportError as exc:
            raise VectorStoreError("pymilvus is not installed") from exc
        self.collection = self.collection_name(namespace)
        self._ready = False
        self.reused = False
        try:
            self.client = MilvusClient(uri=settings.milvus_uri)
            if self.client.has_collection(self.collection):
                if (
                    expected_count is not None
                    and expected_count > 0
                    and self._row_count() == expected_count
                ):
                    # Another worker already embedded this exact corpus.
                    self.reused = True
                    self._ready = True
                    log.info(
                        "retrieval.milvus_reuse",
                        collection=self.collection,
                        rows=expected_count,
                    )
                else:
                    self.client.drop_collection(self.collection)
        except Exception as exc:
            raise VectorStoreError(f"cannot reach Milvus at {settings.milvus_uri}: {exc}") from exc

    @staticmethod
    def collection_name(namespace: str) -> str:
        # Milvus allows 255-char collection names; keep enough of the namespace
        # that content-derived namespaces (ws-<workspace>-<hash>) stay unique.
        safe_ns = re.sub(r"[^a-zA-Z0-9_]", "_", namespace)[:60] or "run"
        return f"research_{safe_ns}"

    @classmethod
    def has_reusable_collection(
        cls, settings: Settings, namespace: str, expected_count: int
    ) -> bool:
        """True when the namespace's collection exists with the expected rows.

        Best-effort probe used by lock waiters; any Milvus error is a False.
        """
        try:
            from pymilvus import MilvusClient

            client = MilvusClient(uri=settings.milvus_uri)
            try:
                name = cls.collection_name(namespace)
                if expected_count <= 0 or not client.has_collection(name):
                    return False
                stats = client.get_collection_stats(name)
                return int(stats.get("row_count", 0)) == expected_count
            finally:
                client.close()
        except Exception:  # noqa: BLE001 - probe never fails the caller
            return False

    def _row_count(self) -> int:
        stats = self.client.get_collection_stats(self.collection)
        return int(stats.get("row_count", 0))

    def upsert(self, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        if not chunks:
            return
        dim = len(vectors[0])
        if not self._ready:
            self.client.create_collection(
                collection_name=self.collection,
                dimension=dim,
                metric_type="COSINE",
                auto_id=True,
            )
            self._ready = True
        rows = [
            {"chunk_id": c.chunk_id, "vector": v} for c, v in zip(chunks, vectors)
        ]
        self.client.insert(collection_name=self.collection, data=rows)

    def search(self, query_vector: list[float], top_k: int) -> list[str]:
        if not self._ready:
            return []
        results = self.client.search(
            collection_name=self.collection,
            data=[query_vector],
            limit=top_k,
            output_fields=["chunk_id"],
        )
        return [hit["entity"]["chunk_id"] for hit in results[0]]

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:  # noqa: BLE001 - closing best effort
            pass


# ---------------------------------------------------------------------------
# Prebuilt-index store (in-memory, no database)
# ---------------------------------------------------------------------------
class StaticVectorStore:
    """Read-only vector store backed by a precomputed chunk_id -> vector map.

    Used by prebuilt indexes so that document chunks do not need to be
    re-embedded at run time.  This serves the offline prebuilt-index path
    only; it is not a database backend and never touches Milvus.
    """

    def __init__(self, vectors: dict[str, list[float]]) -> None:
        self._vectors = vectors

    def upsert(self, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        for chunk, vector in zip(chunks, vectors):
            self._vectors[chunk.chunk_id] = vector

    def search(self, query_vector: list[float], top_k: int) -> list[str]:
        if not self._vectors:
            return []
        ids = list(self._vectors)
        mat = np.array([self._vectors[i] for i in ids], dtype=np.float32)
        q = np.array(query_vector, dtype=np.float32)
        denom = (np.linalg.norm(mat, axis=1) * np.linalg.norm(q)) + 1e-12
        sims = (mat @ q) / denom
        order = np.argsort(-sims)[:top_k]
        return [ids[i] for i in order]

    def close(self) -> None:  # nothing to release
        return None


def build_vector_store(
    settings: Settings, namespace: str, expected_count: int | None = None
) -> VectorStore:
    """Create the Milvus vector store, raising VectorStoreError on failure."""
    return MilvusVectorStore(settings, namespace, expected_count)
