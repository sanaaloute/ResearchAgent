"""Per-workspace hybrid retrieval index.

Each workspace gets:

- a **vector store**: Milvus collection ``ws_<workspace_id>`` (COSINE,
  dynamic fields for chunk metadata).  Milvus is the only supported vector
  database; when it is unreachable the indexing operation raises so the
  ingest task fails loudly (the Celery retry policy handles retries);
- a **BM25 sidecar** over the chunk texts, pickled to
  ``<index_dir>/<workspace_id>.bm25.pkl``.

``search`` fuses BM25 and vector rankings with Reciprocal Rank Fusion
(k = 60).  When embeddings are unavailable the vector leg is skipped with a
warning and BM25-only results are returned (never a silent fake).
"""
from __future__ import annotations

import pickle
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import structlog
from rank_bm25 import BM25Okapi

from app.config import get_settings
from app.services.chunking import ChunkData
from src.config import get_settings as get_core_settings
from app.services.embedding import EmbeddingError, embed_query, embed_texts

logger = structlog.get_logger(__name__)

RRF_K = 60

# Tokenizer: latin words/numbers plus individual CJK characters.
_TOKEN = re.compile(r"[a-z0-9_\.\-%]+|[一-鿿]")


def _tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


@dataclass
class ChunkMeta:
    """Searchable metadata for one chunk (persisted in the BM25 sidecar)."""

    chunk_uid: str
    document_id: str
    chunk_index: int
    heading_path: str
    text: str
    start: int
    end: int


@dataclass
class ScoredChunk(ChunkMeta):
    """A chunk plus its fused relevance score."""

    score: float = 0.0


@dataclass
class _Sidecar:
    """BM25 corpus + metadata manifest for one workspace."""

    metas: list[ChunkMeta] = field(default_factory=list)
    tokens: list[list[str]] = field(default_factory=list)

    def rebuild(self) -> BM25Okapi | None:
        if not self.tokens:
            return None
        return BM25Okapi(self.tokens)


# ---------------------------------------------------------------------------
# Vector backends
# ---------------------------------------------------------------------------
class _VectorBackend(Protocol):
    def upsert(self, entries: list[tuple[str, str, list[float]]]) -> None:
        """Insert (chunk_uid, document_id, vector) rows."""
        ...

    def search(
        self, vector: list[float], top_k: int, document_ids: list[str] | None = None
    ) -> list[str]:
        """Return chunk_uids ordered by descending similarity."""
        ...

    def delete_document(self, document_id: str) -> None: ...

    def drop(self) -> None: ...


def _collection_name(workspace_id: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9_]", "_", workspace_id)
    return f"ws_{safe}"


class _MilvusVectors:
    """Milvus collection ``ws_<workspace_id>`` (COSINE, dynamic fields)."""

    def __init__(self, workspace_id: str, client: Any) -> None:
        self.collection = _collection_name(workspace_id)
        self.client = client
        self._dim: int | None = None

    def _ensure_collection(self, dim: int) -> None:
        if self._dim == dim:
            return
        if not self.client.has_collection(self.collection):
            self.client.create_collection(
                collection_name=self.collection,
                dimension=dim,
                primary_field_name="uid",
                id_type="string",
                vector_field_name="vector",
                metric_type="COSINE",
                auto_id=False,
                enable_dynamic_fields=True,
            )
            logger.info("milvus_collection_created", collection=self.collection, dim=dim)
        self._dim = dim

    def upsert(self, entries: list[tuple[str, str, list[float]]]) -> None:
        if not entries:
            return
        self._ensure_collection(len(entries[0][2]))
        rows = [
            {"uid": uid, "vector": vector, "document_id": document_id}
            for uid, document_id, vector in entries
        ]
        self.client.upsert(self.collection, rows)

    def search(
        self, vector: list[float], top_k: int, document_ids: list[str] | None = None
    ) -> list[str]:
        if not self.client.has_collection(self.collection):
            return []
        kwargs: dict[str, Any] = {}
        if document_ids is not None:
            safe_ids = [document_id.replace('"', "") for document_id in document_ids]
            quoted = ", ".join(f'"{document_id}"' for document_id in safe_ids)
            kwargs["filter"] = f"document_id in [{quoted}]"
        results = self.client.search(
            self.collection, data=[vector], limit=top_k, output_fields=["uid"], **kwargs
        )
        return [str(hit["id"]) for hit in results[0]] if results else []

    def delete_document(self, document_id: str) -> None:
        if not self.client.has_collection(self.collection):
            return
        safe_id = document_id.replace('"', "")
        self.client.delete(self.collection, filter=f'document_id == "{safe_id}"')

    def drop(self) -> None:
        if self.client.has_collection(self.collection):
            self.client.drop_collection(self.collection)


# ---------------------------------------------------------------------------
# Workspace index
# ---------------------------------------------------------------------------
class WorkspaceIndex:
    """Hybrid BM25 + vector index for a single workspace."""

    def __init__(self, workspace_id: str, index_dir: Path) -> None:
        self.workspace_id = workspace_id
        self._dir = index_dir
        self._sidecar_path = index_dir / f"{workspace_id}.bm25.pkl"
        self._sidecar = self._load_sidecar()
        self._vectors: _VectorBackend | None = None
        self.warnings: list[str] = []

    # -- persistence helpers -------------------------------------------------
    def _load_sidecar(self) -> _Sidecar:
        if not self._sidecar_path.is_file():
            return _Sidecar()
        try:
            with self._sidecar_path.open("rb") as handle:
                raw = pickle.load(handle)
            return _Sidecar(
                metas=[ChunkMeta(**meta) for meta in raw["metas"]],
                tokens=[list(tokens) for tokens in raw["tokens"]],
            )
        except Exception as exc:
            logger.warning(
                "bm25_sidecar_corrupt", path=str(self._sidecar_path), error=str(exc)
            )
            return _Sidecar()

    def _save_sidecar(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "metas": [asdict(meta) for meta in self._sidecar.metas],
            "tokens": self._sidecar.tokens,
        }
        with self._sidecar_path.open("wb") as handle:
            pickle.dump(payload, handle)

    # -- vector backend selection ---------------------------------------------
    def _vector_backend(self) -> _VectorBackend:
        if self._vectors is None:
            # Raises when Milvus is unreachable so the ingest task fails
            # loudly instead of silently degrading (Celery retries it).
            self._vectors = _MilvusVectors(self.workspace_id, _connect_milvus())
        return self._vectors

    # -- public API ------------------------------------------------------------
    def index_chunks(
        self, chunks: list[ChunkData], vectors: list[list[float]] | None
    ) -> None:
        """Add chunks to the BM25 leg and (when vectors given) the vector leg."""
        if not chunks:
            return
        if vectors is not None and len(vectors) != len(chunks):
            raise ValueError(
                f"got {len(vectors)} vectors for {len(chunks)} chunks"
            )
        document_id = chunks[0].document_id
        self._remove_from_sidecar(document_id)
        for chunk in chunks:
            self._sidecar.metas.append(
                ChunkMeta(
                    chunk_uid=chunk.chunk_uid,
                    document_id=chunk.document_id,
                    chunk_index=chunk.chunk_index,
                    heading_path=chunk.heading_path,
                    text=chunk.text,
                    start=chunk.start,
                    end=chunk.end,
                )
            )
            self._sidecar.tokens.append(_tokenize(chunk.text))
        self._save_sidecar()

        if vectors is not None:
            backend = self._vector_backend()
            backend.delete_document(document_id)
            backend.upsert(
                [(chunk.chunk_uid, chunk.document_id, vector) for chunk, vector in zip(chunks, vectors)]
            )
        logger.info(
            "chunks_indexed",
            workspace_id=self.workspace_id,
            document_id=document_id,
            count=len(chunks),
        )

    def search(
        self, query: str, top_k: int = 8, document_ids: list[str] | None = None
    ) -> list[ScoredChunk]:
        """BM25 + vector retrieval fused with Reciprocal Rank Fusion (k=60).

        When ``document_ids`` is given, both legs are restricted to chunks of
        those documents (the vector leg via a Milvus metadata filter).
        """
        if not self._sidecar.metas:
            return []
        allowed = set(document_ids) if document_ids is not None else None
        rankings: list[list[str]] = []

        bm25 = self._sidecar.rebuild()
        if bm25 is not None:
            scores = bm25.get_scores(_tokenize(query))
            # Zero-score docs carry no signal; including them would let
            # insertion order leak into the fused ranking.
            order = [
                int(i)
                for i in np.argsort(-scores)
                if scores[int(i)] > 0
                and (allowed is None or self._sidecar.metas[int(i)].document_id in allowed)
            ]
            if order:
                rankings.append([self._sidecar.metas[i].chunk_uid for i in order])

        try:
            query_vector = embed_query(query)
        except EmbeddingError as exc:
            logger.warning(
                "vector_leg_unavailable", workspace_id=self.workspace_id, error=str(exc)
            )
            self.warnings.append(f"vector search unavailable: {exc}")
        else:
            rankings.append(
                self._vector_backend().search(query_vector, top_k=top_k, document_ids=document_ids)
            )

        fused = _reciprocal_rank_fusion(rankings)
        by_uid = {meta.chunk_uid: meta for meta in self._sidecar.metas}
        results: list[ScoredChunk] = []
        for uid, score in fused[:top_k]:
            meta = by_uid.get(uid)
            # Guard: a vector backend that ignores the filter still cannot
            # leak chunks from outside the selection.
            if meta is not None and (allowed is None or meta.document_id in allowed):
                results.append(ScoredChunk(**asdict(meta), score=score))
        return results

    def delete_document(self, document_id: str) -> None:
        """Remove every trace of one document from both index legs."""
        self._remove_from_sidecar(document_id)
        self._save_sidecar()
        self._vector_backend().delete_document(document_id)
        logger.info(
            "document_removed_from_index",
            workspace_id=self.workspace_id,
            document_id=document_id,
        )

    def drop(self) -> None:
        """Destroy the whole workspace index."""
        if self._vectors is not None:
            self._vectors.drop()
        else:
            _MilvusVectors(self.workspace_id, _connect_milvus()).drop()
        self._sidecar = _Sidecar()
        self._sidecar_path.unlink(missing_ok=True)
        logger.info("workspace_index_dropped", workspace_id=self.workspace_id)

    def _remove_from_sidecar(self, document_id: str) -> None:
        kept = [
            (meta, tokens)
            for meta, tokens in zip(self._sidecar.metas, self._sidecar.tokens)
            if meta.document_id != document_id
        ]
        self._sidecar.metas = [meta for meta, _ in kept]
        self._sidecar.tokens = [tokens for _, tokens in kept]


def _connect_milvus() -> Any:
    """Open a Milvus client and verify connectivity (raises on failure)."""
    from pymilvus import MilvusClient

    client = MilvusClient(uri=get_core_settings().milvus_uri)
    client.list_collections()  # forces a round-trip: fail fast when unreachable
    return client


def _reciprocal_rank_fusion(rankings: list[list[str]], k: int = RRF_K) -> list[tuple[str, float]]:
    """Fuse ranked uid lists: score = Σ 1 / (k + rank)."""
    fused: dict[str, float] = {}
    for ranking in rankings:
        for rank, uid in enumerate(ranking):
            fused[uid] = fused.get(uid, 0.0) + 1.0 / (k + rank + 1)
    return sorted(fused.items(), key=lambda item: item[1], reverse=True)


def _workspace_index(workspace_id: str) -> WorkspaceIndex:
    return WorkspaceIndex(workspace_id, Path(get_settings().index_dir))


# ---------------------------------------------------------------------------
# Module-level API
# ---------------------------------------------------------------------------
def index_chunks(workspace_id: str, chunks: list[ChunkData]) -> list[str]:
    """Embed and index chunks; returns non-fatal warnings.

    When the embedding endpoint is unavailable the chunks are still indexed
    for BM25 and a warning is recorded — retrieval degrades to lexical-only
    instead of failing the whole ingestion.
    """
    index = _workspace_index(workspace_id)
    if not chunks:
        return index.warnings
    try:
        vectors: list[list[float]] | None = embed_texts([chunk.text for chunk in chunks])
    except EmbeddingError as exc:
        logger.warning("embedding_unavailable", workspace_id=workspace_id, error=str(exc))
        index.warnings.append(f"vector indexing skipped: {exc}")
        vectors = None
    index.index_chunks(chunks, vectors)
    return index.warnings


def search(
    workspace_id: str,
    query: str,
    top_k: int = 8,
    document_ids: list[str] | None = None,
) -> list[ScoredChunk]:
    """Hybrid search over a workspace's indexed chunks.

    When ``document_ids`` is given, retrieval is restricted to chunks of
    those documents.
    """
    return _workspace_index(workspace_id).search(query, top_k=top_k, document_ids=document_ids)


def delete_document(workspace_id: str, document_id: str) -> None:
    """Remove a document's chunks from the workspace index."""
    _workspace_index(workspace_id).delete_document(document_id)


def drop_workspace(workspace_id: str) -> None:
    """Destroy the entire index of a workspace."""
    _workspace_index(workspace_id).drop()
