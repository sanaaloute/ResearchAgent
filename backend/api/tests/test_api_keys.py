"""API key lifecycle tests: create, list (prefix only), revoke, X-API-Key auth."""
from __future__ import annotations

from conftest import bearer


async def test_create_returns_plaintext_once(client, user_factory):
    user = await user_factory("key-owner@example.com")
    headers = bearer(user["tokens"])

    created = await client.post(
        "/api/v1/api-keys", json={"name": "ci-bot", "scopes": ["research:run"]}, headers=headers
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["key"].startswith("drk_")
    assert body["prefix"] == body["key"][:12]
    assert body["scopes"] == ["research:run"]

    listing = await client.get("/api/v1/api-keys", headers=headers)
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert listing.json()["total"] == 1
    assert items[0]["prefix"] == body["prefix"]
    # The plaintext key is never exposed by the list endpoint.
    assert "key" not in items[0]
    assert "hashed_key" not in items[0]


async def test_x_api_key_auth_path(client, user_factory):
    user = await user_factory("key-auth@example.com")
    created = await client.post(
        "/api/v1/api-keys", json={"name": "script"}, headers=bearer(user["tokens"])
    )
    key = created.json()["key"]

    me = await client.get("/api/v1/auth/me", headers={"X-API-Key": key})
    assert me.status_code == 200
    assert me.json()["email"] == "key-auth@example.com"

    bogus = await client.get("/api/v1/auth/me", headers={"X-API-Key": key + "x"})
    assert bogus.status_code == 401


async def test_revoke_disables_key(client, user_factory):
    user = await user_factory("key-revoke@example.com")
    headers = bearer(user["tokens"])
    created = await client.post("/api/v1/api-keys", json={"name": "temp"}, headers=headers)
    body = created.json()

    revoked = await client.delete(f"/api/v1/api-keys/{body['id']}", headers=headers)
    assert revoked.status_code == 204

    me = await client.get("/api/v1/auth/me", headers={"X-API-Key": body["key"]})
    assert me.status_code == 401

    listing = await client.get("/api/v1/api-keys", headers=headers)
    assert listing.json()["items"][0]["revoked"] is True


async def test_cannot_revoke_other_users_key(client, user_factory):
    owner = await user_factory("key-a@example.com")
    other = await user_factory("key-b@example.com")
    created = await client.post(
        "/api/v1/api-keys", json={"name": "mine"}, headers=bearer(owner["tokens"])
    )
    key_id = created.json()["id"]
    resp = await client.delete(f"/api/v1/api-keys/{key_id}", headers=bearer(other["tokens"]))
    assert resp.status_code == 404
