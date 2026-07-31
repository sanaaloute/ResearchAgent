"""Redis-backed report cache for recurrent research questions.

If Redis is not configured, not installed, or unreachable, the cache degrades
gracefully to a no-op so the graph still runs normally.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Optional

from ..config import Settings
from ..logging_config import get_logger

logger = get_logger("storage.cache")

try:
    from redis import Redis
    from redis.exceptions import ConnectionError as RedisConnectionError
except ImportError:  # pragma: no cover - redis is optional in test environments
    Redis = None  # type: ignore[misc, assignment]
    RedisConnectionError = ConnectionError  # type: ignore[misc, assignment]


class ReportCache:
    """Cache completed reports by question + document input set.

    The cache key is derived from the normalized question and the sorted list of
    document input paths, so asking the same question against the same document
    set returns the previously generated report without re-running the graph.
    """

    def __init__(self, settings: Settings) -> None:
        self._ttl = max(0, settings.redis_cache_ttl_seconds)
        self._client: Optional[Any] = None
        self._url = (settings.redis_url or "").strip()
        if not self._url or Redis is None:
            return

        try:
            self._client = Redis.from_url(self._url, decode_responses=True)
            self._client.ping()
            logger.info("storage.cache.redis_ready", url=self._url)
        except Exception as exc:  # noqa: BLE001
            self._client = None
            logger.warning("storage.cache.redis_unavailable", url=self._url, error=str(exc))

    @staticmethod
    def _cache_key(
        question: str,
        documents: list[str],
        workspace_id: str | None = None,
        model: str | None = None,
    ) -> str:
        """Stable key for a tenant + question + document input set + model."""
        normalized = json.dumps(
            {
                "workspace_id": workspace_id or "",
                "model": model or "",
                "question": question.strip().lower(),
                "documents": sorted(
                    Path(p).resolve().as_posix() for p in documents
                ),
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        return f"research:report:{digest}"

    def get(
        self,
        question: str,
        documents: list[str],
        workspace_id: str | None = None,
        model: str | None = None,
    ) -> Optional[dict[str, Any]]:
        """Return cached report payload, or None when not cached / unavailable."""
        if self._client is None:
            return None
        key = self._cache_key(question, documents, workspace_id, model)
        try:
            raw = self._client.get(key)
            if raw is None:
                return None
            payload = json.loads(raw)
            logger.info("storage.cache.hit", key=key)
            return payload
        except Exception as exc:  # noqa: BLE001
            logger.warning("storage.cache.get_failed", key=key, error=str(exc))
            return None

    def set(
        self,
        question: str,
        documents: list[str],
        payload: dict[str, Any],
        workspace_id: str | None = None,
        model: str | None = None,
    ) -> None:
        """Store a completed report payload with the configured TTL."""
        if self._client is None or self._ttl <= 0:
            return
        key = self._cache_key(question, documents, workspace_id, model)
        try:
            value = json.dumps(payload, ensure_ascii=False, default=str)
            self._client.setex(key, self._ttl, value)
            logger.info("storage.cache.stored", key=key, ttl=self._ttl)
        except Exception as exc:  # noqa: BLE001
            logger.warning("storage.cache.set_failed", key=key, error=str(exc))

    def clear(
        self,
        question: str,
        documents: list[str],
        workspace_id: str | None = None,
        model: str | None = None,
    ) -> None:
        """Delete a cached entry (useful for tests)."""
        if self._client is None:
            return
        key = self._cache_key(question, documents, workspace_id, model)
        try:
            self._client.delete(key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("storage.cache.clear_failed", key=key, error=str(exc))

    def clear_all(self) -> None:
        """Delete every cached report entry."""
        if self._client is None:
            return
        try:
            for key in self._client.scan_iter(match="research:report:*"):
                self._client.delete(key)
            logger.info("storage.cache.cleared_all")
        except Exception as exc:  # noqa: BLE001
            logger.warning("storage.cache.clear_all_failed", error=str(exc))
