"""Access-token revocation via a Redis-backed JWT ``jti`` denylist.

Logout writes the access token's ``jti`` to Redis with a TTL equal to the
token's remaining lifetime, so denylist entries expire exactly when the
token would have anyway. ``get_current_user`` rejects denylisted tokens.

Failure policy: fail OPEN. When Redis is unreachable, ``is_revoked`` logs a
warning and treats the token as not revoked — availability over strictness,
mirroring the rate limiter's in-memory fallback. The tradeoff: during a
Redis outage, logged-out access tokens remain usable until their natural
expiry (short, ``jwt_access_ttl_seconds``) instead of every request 401ing.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any

import structlog

from app.config import get_settings

logger = structlog.get_logger(__name__)

_KEY_PREFIX = "revoke:jti:"


@lru_cache
def _client() -> Any:
    import redis.asyncio as aioredis

    return aioredis.from_url(
        get_settings().redis_url, socket_timeout=1, socket_connect_timeout=1
    )


async def revoke_token(jti: str, ttl_seconds: int) -> None:
    """Denylist ``jti`` for the token's remaining lifetime; never raises."""
    if ttl_seconds <= 0:
        return
    try:
        await _client().set(f"{_KEY_PREFIX}{jti}", 1, ex=ttl_seconds)
    except Exception as exc:  # noqa: BLE001 — denylist writes are best-effort
        logger.warning("token_revoke_failed", error=str(exc))


async def is_revoked(jti: str) -> bool:
    """Return True when ``jti`` is on the denylist; fails open (see module docstring)."""
    try:
        return bool(await _client().exists(f"{_KEY_PREFIX}{jti}"))
    except Exception as exc:  # noqa: BLE001 — fail open on Redis outage
        logger.warning("token_revocation_check_failed", error=str(exc))
        return False
