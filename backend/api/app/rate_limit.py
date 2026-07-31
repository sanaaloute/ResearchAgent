"""Process-wide slowapi rate limiter.

The limiter is a module-level singleton so routers can decorate endpoints at
import time while tests and the app factory share the same instance (e.g. to
toggle ``limiter.enabled``). Storage is Redis-backed when reachable and falls
back to in-memory otherwise.
"""
from __future__ import annotations

import socket
from urllib.parse import urlparse

import structlog
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.config import get_settings
from app.security.jwt import decode_token

logger = structlog.get_logger(__name__)


def rate_limit_key(request) -> str:
    """Key buckets by authenticated user id, falling back to remote IP.

    Behind nginx every client shares one remote address, so IP-only keying
    would put all users in one bucket. The bearer token is decoded with the
    usual JWT helper; an absent or invalid token never fails the request —
    it just falls back to the IP bucket.
    """
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        try:
            subject = decode_token(token.strip(), expected_type="access").get("sub")
        except Exception:  # noqa: BLE001 — bad tokens fall back to IP keying
            subject = None
        if subject:
            return f"user:{subject}"
    return get_remote_address(request)


def _redis_reachable(url: str, timeout: float = 0.5) -> bool:
    """Cheap synchronous TCP probe for the configured Redis instance."""
    try:
        parsed = urlparse(url)
        host = parsed.hostname or "localhost"
        port = parsed.port or 6379
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _pick_storage_uri() -> str:
    redis_url = get_settings().redis_url
    if _redis_reachable(redis_url):
        logger.info("rate_limit_storage", backend="redis", url=redis_url)
        return redis_url
    logger.warning("rate_limit_storage_fallback", backend="memory", redis_url=redis_url)
    return "memory://"


limiter: Limiter = Limiter(
    key_func=rate_limit_key,
    storage_uri=_pick_storage_uri(),
    default_limits=[],
)
