"""Cross-worker index snapshots (opt-in, duck-typed store).

Research runs share a content-derived namespace (``ws-<workspace>-<hash>``).
Workers that miss the in-process registry for a namespace can avoid
re-tokenizing/re-embedding by reusing shared artifacts:

- a pickled BM25 snapshot (tokenized corpus + chunk ids) held by the store
- the already-embedded Milvus collection for the namespace (see vector.py)

The core never imports Redis: callers pass any object implementing::

    load(namespace) -> bytes | None
    save(namespace, payload: bytes) -> None
    acquire_lock(namespace, ttl_seconds) -> bool
    release_lock(namespace) -> None

The API worker passes a Redis-backed implementation
(``app.services.index_snapshots.RedisIndexSnapshotStore``); the CLI passes
None and keeps the previous build-everything behavior.

SECURITY: snapshots are pickled INTERNAL data and ``pickle.loads`` executes
code on untrusted input.  Only persist snapshots to stores that are not
user-writable (the platform Redis is not reachable by tenants).
"""
from __future__ import annotations

import pickle
from typing import Protocol

from ..logging_config import get_logger
from ..state.models import Chunk
from .bm25 import BM25Index

log = get_logger("retrieval.snapshot")

# The Redis-backed store applies this TTL to snapshot keys; locks use
# LOCK_TTL_SECONDS.  Engine-side wait/poll constants live in engine.py.
SNAPSHOT_TTL_SECONDS = 24 * 60 * 60  # 24h
LOCK_TTL_SECONDS = 300

_SNAPSHOT_VERSION = 1


class SnapshotStore(Protocol):
    """Duck-typed contract for cross-worker snapshot storage."""

    def load(self, namespace: str) -> bytes | None: ...
    def save(self, namespace: str, payload: bytes) -> None: ...
    def acquire_lock(self, namespace: str, ttl_seconds: int) -> bool: ...
    def release_lock(self, namespace: str) -> None: ...


def dump_bm25_snapshot(bm25: BM25Index) -> bytes:
    """Serialize the BM25 leg: chunk ids (order) + tokenized corpus.

    The rank_bm25 object itself is rebuilt from the tokens on restore —
    cheaper than re-tokenizing, and avoids depending on its pickle layout.
    """
    payload = {
        "version": _SNAPSHOT_VERSION,
        "chunk_ids": [c.chunk_id for c in bm25.chunks],
        "tokens": bm25.tokens,
    }
    return pickle.dumps(payload)


def restore_bm25_snapshot(
    store: SnapshotStore, namespace: str, chunks: list[Chunk]
) -> BM25Index | None:
    """Rebuild a BM25Index from the store snapshot, or None when unusable.

    A snapshot is only usable when its chunk ids match the current chunks
    exactly (same corpus, same order); any corruption/mismatch is a miss,
    never an error.
    """
    try:
        raw = store.load(namespace)
    except Exception as exc:  # noqa: BLE001 - a broken store degrades to a miss
        log.warning("snapshot.load_failed", namespace=namespace, error=str(exc))
        return None
    if not raw:
        return None
    try:
        payload = pickle.loads(raw)
        if payload.get("version") != _SNAPSHOT_VERSION:
            return None
        if payload.get("chunk_ids") != [c.chunk_id for c in chunks]:
            return None
        return BM25Index.from_tokens(chunks, payload["tokens"])
    except Exception as exc:  # noqa: BLE001 - corrupt snapshot: rebuild instead
        log.warning("snapshot.restore_failed", namespace=namespace, error=str(exc))
        return None


def save_bm25_snapshot(store: SnapshotStore, namespace: str, bm25: BM25Index) -> None:
    """Persist the BM25 leg of a freshly built index (best-effort)."""
    try:
        store.save(namespace, dump_bm25_snapshot(bm25))
    except Exception as exc:  # noqa: BLE001 - snapshots are an optimization
        log.warning("snapshot.save_failed", namespace=namespace, error=str(exc))
