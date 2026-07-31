"""Tests for the user-keyed rate-limit bucket function."""
from __future__ import annotations

from types import SimpleNamespace

from app.rate_limit import rate_limit_key
from app.security.jwt import create_access_token


def _request(headers: dict[str, str] | None = None, host: str = "10.0.0.1"):
    return SimpleNamespace(headers=headers or {}, client=SimpleNamespace(host=host))


def test_key_prefers_authenticated_user_id():
    token = create_access_token("user-abc-123")
    key = rate_limit_key(_request({"authorization": f"Bearer {token}"}))
    assert key == "user:user-abc-123"


def test_key_falls_back_to_ip_without_token():
    assert rate_limit_key(_request()) == "10.0.0.1"


def test_key_falls_back_to_ip_for_invalid_token():
    req = _request({"authorization": "Bearer not-a-real-token"})
    assert rate_limit_key(req) == "10.0.0.1"


def test_key_falls_back_to_ip_for_refresh_token():
    from app.security.jwt import create_refresh_token

    token, _, _ = create_refresh_token("user-abc-123")
    req = _request({"authorization": f"Bearer {token}"})
    assert rate_limit_key(req) == "10.0.0.1"


def test_different_users_get_different_buckets_same_ip():
    req_a = _request({"authorization": f"Bearer {create_access_token('user-a')}"})
    req_b = _request({"authorization": f"Bearer {create_access_token('user-b')}"})
    assert rate_limit_key(req_a) != rate_limit_key(req_b)
