"""Redis-backed cross-worker index snapshot store.

Implements the duck-typed ``src.retrieval.snapshot.SnapshotStore`` contract so
workers that miss the in-process index registry for a content-derived
namespace (``ws-<workspace>-<hash>``) can reuse another worker's BM25 snapshot
instead of re-tokenizing, and coordinate builds with a short-lived lock.

Keys: ``idx:<namespace>`` (snapshot, TTL 24h) and ``idx:lock:<namespace>``
(build lock, NX + TTL).  Snapshots are pickled INTERNAL data — Redis here is
platform infrastructure and is not user-writable, so unpickling is safe.

Every method fails soft (logged, no raise): a dead Redis must never break a
research run — the core simply rebuilds the index like before.
"""
from __future__ import annotations

from typing import Any

import structlog

from app.config import get_settings
from src.retrieval.snapshot import LOCK_TTL_SECONDS, SNAPSHOT_TTL_SECONDS

logger = structlog.get_logger(__name__)


class RedisIndexSnapshotStore:
    """SnapshotStore implementation over the platform Redis."""

    def __init__(self, redis_client: Any) -> None:
        self._redis = redis_client

    @classmethod
    def from_settings(cls) -> "RedisIndexSnapshotStore":
        import redis

        return cls(
            redis.Redis.from_url(
                get_settings().redis_url, socket_timeout=2, socket_connect_timeout=2
            )
        )

    @staticmethod
    def _key(namespace: str) -> str:
        return f"idx:{namespace}"

    @staticmethod
    def _lock_key(namespace: str) -> str:
        return f"idx:lock:{namespace}"

    def load(self, namespace: str) -> bytes | None:
        try:
            return self._redis.get(self._key(namespace))
        except Exception as exc:  # noqa: BLE001 - fail soft: snapshot miss
            logger.warning("index_snapshot_load_failed", namespace=namespace, error=str(exc))
            return None

    def save(self, namespace: str, payload: bytes) -> None:
        try:
            self._redis.set(self._key(namespace), payload, ex=SNAPSHOT_TTL_SECONDS)
        except Exception as exc:  # noqa: BLE001 - snapshots are an optimization
            logger.warning("index_snapshot_save_failed", namespace=namespace, error=str(exc))

    def acquire_lock(self, namespace: str, ttl_seconds: int = LOCK_TTL_SECONDS) -> bool:
        try:
            return bool(
                self._redis.set(self._lock_key(namespace), "1", nx=True, ex=ttl_seconds)
            )
        except Exception as exc:  # noqa: BLE001 - without Redis, proceed unlocked
            logger.warning("index_lock_failed", namespace=namespace, error=str(exc))
            return True

    def release_lock(self, namespace: str) -> None:
        try:
            self._redis.delete(self._lock_key(namespace))
        except Exception as exc:  # noqa: BLE001 - lock TTL cleans up anyway
            logger.warning("index_unlock_failed", namespace=namespace, error=str(exc))
