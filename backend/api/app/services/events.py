"""Run-progress event bus: Redis pub/sub with a graceful no-op fallback.

Workers publish JSON events on ``run:<run_id>``; the SSE endpoint subscribes.
When Redis is unreachable, publishing degrades to a logged no-op and the SSE
endpoint falls back to database polling.
"""
from __future__ import annotations

import json
import time
from functools import lru_cache
from typing import Any

import structlog

from app.config import get_settings

logger = structlog.get_logger(__name__)

# After a connection failure, publishing is skipped for this many seconds so
# a dead Redis never slows down task execution.
_FAILURE_COOLDOWN_SECONDS = 60.0
_last_failure_at = 0.0


def run_channel(run_id: str) -> str:
    return f"run:{run_id}"


@lru_cache
def _client() -> Any:
    import redis

    return redis.Redis.from_url(
        get_settings().redis_url, socket_timeout=1, socket_connect_timeout=1
    )


def publish_run_event(run_id: str, event_type: str, **data: Any) -> None:
    """Publish a progress event; never raises into the caller."""
    global _last_failure_at
    if time.monotonic() - _last_failure_at < _FAILURE_COOLDOWN_SECONDS:
        return
    try:
        payload = json.dumps({"type": event_type, **data}, ensure_ascii=False, default=str)
        _client().publish(run_channel(run_id), payload)
    except Exception as exc:  # noqa: BLE001 — progress events are best-effort
        _last_failure_at = time.monotonic()
        logger.warning("event_publish_failed", run_id=run_id, error=str(exc))
