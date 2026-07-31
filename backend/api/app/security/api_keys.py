"""API key generation and verification.

Keys look like ``drk_<random>``; only the SHA-256 hash is stored.
The short ``prefix`` is kept in plaintext for display and lookup.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

KEY_PREFIX = "drk_"
_PREFIX_DISPLAY_LEN = 8  # characters after "drk_" kept for display


def generate_api_key() -> tuple[str, str, str]:
    """Generate a new API key; returns ``(key, prefix, hashed_key)``."""
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    return key, key_prefix(key), hash_api_key(key)


def key_prefix(key: str) -> str:
    """The non-secret display prefix of a key (e.g. ``drk_ab12cd34``)."""
    return key[: len(KEY_PREFIX) + _PREFIX_DISPLAY_LEN]


def hash_api_key(key: str) -> str:
    """SHA-256 hash of an API key, as stored in the database."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def verify_api_key(key: str, hashed_key: str) -> bool:
    """Constant-time verification of a presented key against its stored hash."""
    return hmac.compare_digest(hash_api_key(key), hashed_key)
