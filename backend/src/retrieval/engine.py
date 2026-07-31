"""Hybrid retrieval engine: BM25 + vector search -> RRF -> rerank.

The assembled index is NOT part of the checkpointed graph state (BM25 objects
and DB clients are not serializable).  It lives in an in-process registry
keyed by thread_id; after a process restart it is transparently rebuilt from
the checkpointed chunks if a research branch needs it again.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from ..config import Settings
from ..logging_config import get_logger
from ..state.models import Chunk
from . import snapshot
from .bm25 import BM25Index
from .rerank import build_reranker
from .rrf import reciprocal_rank_fusion
from .vector import (
    MilvusVectorStore,
    StaticVectorStore,
    VectorStore,
    VectorStoreError,
    build_vector_store,
    embed_query,
    embed_texts,
)

log = get_logger("retrieval.engine")

# Cross-worker build coordination (only when a snapshot store is provided):
# a worker that loses the build lock polls this long for the shared artifacts,
# then builds without the lock anyway — availability first.
LOCK_WAIT_SECONDS = 60.0
LOCK_POLL_INTERVAL_SECONDS = 2.0


@dataclass
class HybridIndex:
    chunks: list[Chunk]
    bm25: BM25Index
    vector_store: VectorStore | None = None
    reranker: object | None = None
    vector_enabled: bool = False
    limitations: list[str] = field(default_factory=list)

    def search(self, settings: Settings, query: str) -> list[Chunk]:
        top_k = settings.retrieval_top_k
        bm25_hits = [c for c, _ in self.bm25.search(query, top_k)]
        rankings = [bm25_hits]
        if self.vector_enabled and self.vector_store is not None:
            try:
                qv = embed_query(settings, query)
                by_id = {c.chunk_id: c for c in self.chunks}
                vec_hits = [
                    by_id[cid]
                    for cid in self.vector_store.search(qv, top_k)
                    if cid in by_id
                ]
                rankings.append(vec_hits)
            except VectorStoreError as exc:
                log.error("retrieval.vector_query_failed", error=str(exc))
        fused = [c for c, _ in reciprocal_rank_fusion(rankings, k=settings.rrf_k, top_k=top_k)]
        if self.reranker is not None:
            return self.reranker.rerank(query, fused, settings.rerank_top_k)  # type: ignore[attr-defined]
        return fused[: settings.rerank_top_k]


def build_index(
    settings: Settings,
    chunks: list[Chunk],
    namespace: str,
    snapshot_store: snapshot.SnapshotStore | None = None,
) -> HybridIndex:
    """Build BM25 + vector (+reranker) index from chunks.

    With a ``snapshot_store`` the BM25 leg is restored from the shared
    snapshot when the chunk ids match (no re-tokenizing) and the refreshed
    snapshot is saved back after the build.  The vector leg reuses an
    existing Milvus collection whose row count matches the chunks (see
    ``MilvusVectorStore``), skipping the embedding call entirely.
    """
    limitations: list[str] = []
    bm25: BM25Index | None = None
    if snapshot_store is not None:
        bm25 = snapshot.restore_bm25_snapshot(snapshot_store, namespace, chunks)
        if bm25 is not None:
            log.info("retrieval.bm25_snapshot_hit", namespace=namespace)
    if bm25 is None:
        bm25 = BM25Index(chunks)
    vector_store: VectorStore | None = None
    vector_enabled = False
    try:
        vector_store = build_vector_store(settings, namespace, expected_count=len(chunks))
        if getattr(vector_store, "reused", False):
            # Collection already holds exactly this corpus: nothing to embed.
            vector_enabled = True
        else:
            vectors = embed_texts(settings, [c.text for c in chunks])
            vector_store.upsert(chunks, vectors)
            vector_enabled = True
    except VectorStoreError as exc:
        log.error("retrieval.vector_index_failed", error=str(exc))
        limitations.append(
            f"vector retrieval unavailable ({exc}); fell back to BM25-only retrieval"
        )
        if vector_store is not None:
            vector_store.close()
            vector_store = None
    reranker = build_reranker(settings)
    if snapshot_store is not None:
        snapshot.save_bm25_snapshot(snapshot_store, namespace, bm25)
    return HybridIndex(
        chunks=chunks,
        bm25=bm25,
        vector_store=vector_store,
        reranker=reranker,
        vector_enabled=vector_enabled,
        limitations=limitations,
    )


def build_prebuilt_hybrid_index(
    chunks: list[Chunk], vectors: dict[str, list[float]], settings: Settings
) -> HybridIndex:
    """Build a hybrid index from a precomputed chunk/vector bundle (no embedding)."""
    bm25 = BM25Index(chunks)
    reranker = build_reranker(settings)
    return HybridIndex(
        chunks=chunks,
        bm25=bm25,
        vector_store=StaticVectorStore(vectors),
        reranker=reranker,
        vector_enabled=True,
        limitations=[],
    )


class IndexRegistry:
    """thread_id -> HybridIndex, with rebuild-on-miss after process restart."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._indexes: dict[str, HybridIndex] = {}

    def put(self, namespace: str, index: HybridIndex) -> None:
        with self._lock:
            old = self._indexes.get(namespace)
            if old and old.vector_store:
                old.vector_store.close()
            self._indexes[namespace] = index

    def get(
        self, namespace: str
    ) -> HybridIndex | None:
        with self._lock:
            return self._indexes.get(namespace)

    def get_or_rebuild(
        self,
        settings: Settings,
        namespace: str,
        chunks: list[Chunk],
        snapshot_store: snapshot.SnapshotStore | None = None,
    ) -> HybridIndex:
        with self._lock:
            index = self._indexes.get(namespace)
        if index is not None and len(index.chunks) == len(chunks):
            return index

        # Try a prebuilt index whose chunks match before falling back to embedding.
        from .prebuilt import find_prebuilt_for_chunks

        prebuilt = find_prebuilt_for_chunks(chunks)
        if prebuilt is not None:
            log.info(
                "retrieval.prebuilt_reuse",
                namespace=namespace,
                name=prebuilt.name,
                chunks=len(prebuilt.chunks),
            )
            index = build_prebuilt_hybrid_index(
                prebuilt.chunks, prebuilt.vectors, settings
            )
            self.put(namespace, index)
            return index

        if snapshot_store is not None:
            index = _build_shared(settings, namespace, chunks, snapshot_store)
        else:
            log.info("retrieval.index_rebuild", namespace=namespace)
            index = build_index(settings, chunks, namespace)
        self.put(namespace, index)
        return index


def _shared_artifacts_ready(
    settings: Settings, namespace: str, chunks: list[Chunk], store
) -> bool:
    """Probe: can an index be assembled from shared artifacts without embedding?"""
    try:
        if store.load(namespace):
            return True
    except Exception:  # noqa: BLE001 - probe never fails the caller
        pass
    return MilvusVectorStore.has_reusable_collection(settings, namespace, len(chunks))


def _build_shared(
    settings: Settings,
    namespace: str,
    chunks: list[Chunk],
    store: snapshot.SnapshotStore,
) -> HybridIndex:
    """Build an index shared across workers, guarded by a short-lived lock.

    The lock winner builds (reusing any shared artifacts) and refreshes the
    snapshot; losers poll briefly for those artifacts and then reuse them.
    On poll timeout the loser builds WITHOUT the lock — duplicated embedding
    is preferred over an unavailable index (availability first).
    """
    if store.acquire_lock(namespace, snapshot.LOCK_TTL_SECONDS):
        try:
            log.info("retrieval.shared_build_lock_acquired", namespace=namespace)
            return build_index(settings, chunks, namespace, snapshot_store=store)
        finally:
            store.release_lock(namespace)

    log.info("retrieval.shared_build_wait", namespace=namespace)
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while time.monotonic() < deadline:
        time.sleep(LOCK_POLL_INTERVAL_SECONDS)
        if _shared_artifacts_ready(settings, namespace, chunks, store):
            log.info("retrieval.shared_build_reuse", namespace=namespace)
            return build_index(settings, chunks, namespace, snapshot_store=store)
    log.warning("retrieval.shared_build_lock_timeout", namespace=namespace)
    return build_index(settings, chunks, namespace, snapshot_store=store)


_REGISTRY = IndexRegistry()


def get_registry() -> IndexRegistry:
    return _REGISTRY
