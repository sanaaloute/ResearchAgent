"""JWT access/refresh token creation and verification.

Refresh tokens are opaque to the client but are also JWTs; only their
SHA-256 hash is persisted in the ``refresh_tokens`` table so a database
leak does not compromise active sessions.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from app.config import get_settings

ALGORITHM = "HS256"


class TokenError(Exception):
    """Raised when a token is invalid, expired, or of the wrong type."""


def hash_token(token: str) -> str:
    """SHA-256 hash of a token, as stored in the database."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _encode(subject: str, token_type: str, ttl_seconds: int, extra: dict[str, Any] | None) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": subject,
        "type": token_type,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
        "jti": str(uuid.uuid4()),
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM)


def create_access_token(user_id: str, extra: dict[str, Any] | None = None) -> str:
    """Create a short-lived access token for a user."""
    return _encode(user_id, "access", get_settings().jwt_access_ttl_seconds, extra)


def create_refresh_token(user_id: str) -> tuple[str, str, datetime]:
    """Create a refresh token; returns ``(token, token_hash, expires_at)``."""
    settings = get_settings()
    token = _encode(user_id, "refresh", settings.jwt_refresh_ttl_seconds, None)
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=settings.jwt_refresh_ttl_seconds)
    return token, hash_token(token), expires_at


def decode_token(token: str, expected_type: str | None = None) -> dict[str, Any]:
    """Decode and validate a token; raises :class:`TokenError` on failure."""
    try:
        payload: dict[str, Any] = jwt.decode(
            token, get_settings().jwt_secret, algorithms=[ALGORITHM]
        )
    except jwt.PyJWTError as exc:
        raise TokenError(str(exc)) from exc
    if expected_type is not None and payload.get("type") != expected_type:
        raise TokenError(f"expected a {expected_type!r} token")
    return payload
