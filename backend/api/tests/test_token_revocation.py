"""Access-token revocation: Redis-backed jti denylist on logout."""
from __future__ import annotations

import pytest

from app.security import revocation
from conftest import DEFAULT_PASSWORD, bearer


class FakeRedis:
    """Minimal in-memory stand-in for the async Redis client (TTLs ignored)."""

    def __init__(self) -> None:
        self._store: dict[str, str] = {}

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        self._store[key] = value

    async def exists(self, key: str) -> int:
        return int(key in self._store)


@pytest.fixture
def fake_redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(revocation, "_client", lambda: fake)
    return fake


async def test_logout_revokes_access_token(client, user_factory, fake_redis):
    data = await user_factory("revoke@example.com")
    tokens = data["tokens"]

    me = await client.get("/api/v1/auth/me", headers=bearer(tokens))
    assert me.status_code == 200

    resp = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": tokens["refresh_token"]},
        headers=bearer(tokens),
    )
    assert resp.status_code == 204

    reuse = await client.get("/api/v1/auth/me", headers=bearer(tokens))
    assert reuse.status_code == 401


async def test_other_tokens_unaffected_by_logout(client, user_factory, fake_redis):
    first = await user_factory("first@example.com")
    second = await user_factory("second@example.com")

    resp = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": first["tokens"]["refresh_token"]},
        headers=bearer(first["tokens"]),
    )
    assert resp.status_code == 204

    me = await client.get("/api/v1/auth/me", headers=bearer(second["tokens"]))
    assert me.status_code == 200


async def test_requests_work_without_redis(client, user_factory):
    # conftest points REDIS_URL at an unreachable port and _client is not
    # patched here: checks fail open, so requests keep working.
    data = await user_factory("noredis@example.com")
    me = await client.get("/api/v1/auth/me", headers=bearer(data["tokens"]))
    assert me.status_code == 200

    resp = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": data["tokens"]["refresh_token"]},
        headers=bearer(data["tokens"]),
    )
    assert resp.status_code == 204

    # Fail-open: the denylist write was dropped, so the token is still valid.
    still = await client.get("/api/v1/auth/me", headers=bearer(data["tokens"]))
    assert still.status_code == 200


async def test_login_after_logout_issues_fresh_working_token(client, user_factory, fake_redis):
    await user_factory("relogin@example.com")
    login = await client.post(
        "/api/v1/auth/login", json={"email": "relogin@example.com", "password": DEFAULT_PASSWORD}
    )
    assert login.status_code == 200
    tokens = login.json()["tokens"]

    await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": tokens["refresh_token"]},
        headers=bearer(tokens),
    )
    assert (await client.get("/api/v1/auth/me", headers=bearer(tokens))).status_code == 401

    again = await client.post(
        "/api/v1/auth/login", json={"email": "relogin@example.com", "password": DEFAULT_PASSWORD}
    )
    assert again.status_code == 200
    me = await client.get("/api/v1/auth/me", headers=bearer(again.json()["tokens"]))
    assert me.status_code == 200
