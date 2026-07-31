"""Auth flow tests: register, login, refresh rotation, logout, me, invites."""
from __future__ import annotations

from conftest import DEFAULT_PASSWORD, bearer, upgrade_to_standard


async def test_register_without_org(client):
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": "solo@example.com", "password": DEFAULT_PASSWORD, "full_name": "Solo"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["user"]["email"] == "solo@example.com"
    assert body["user"]["is_active"] is True
    tokens = body["tokens"]
    assert tokens["token_type"] == "bearer"
    assert tokens["expires_in"] > 0
    assert tokens["access_token"] and tokens["refresh_token"]


async def test_register_with_org_creates_org_and_default_workspace(client, user_factory):
    data = await user_factory("owner@example.com", organization_name="Acme Corp")
    headers = bearer(data["tokens"])

    orgs = await client.get("/api/v1/orgs", headers=headers)
    assert orgs.status_code == 200, orgs.text
    assert orgs.json()["total"] == 1
    org = orgs.json()["items"][0]
    assert org["name"] == "Acme Corp"
    assert org["role"] == "owner"
    assert org["slug"].startswith("acme-corp")

    workspaces = await client.get(f"/api/v1/workspaces?org_id={org['id']}", headers=headers)
    assert workspaces.status_code == 200, workspaces.text
    names = [w["name"] for w in workspaces.json()["items"]]
    assert names == ["General"]


async def test_register_duplicate_email_conflict(client, user_factory):
    await user_factory("dup@example.com")
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": "dup@example.com", "password": DEFAULT_PASSWORD, "full_name": "Dup"},
    )
    assert resp.status_code == 409


async def test_register_rejects_weak_password(client):
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": "weak@example.com", "password": "short", "full_name": "Weak"},
    )
    assert resp.status_code == 422


async def test_login_success_and_me(client, user_factory):
    await user_factory("login@example.com", full_name="Login User")
    resp = await client.post(
        "/api/v1/auth/login", json={"email": "login@example.com", "password": DEFAULT_PASSWORD}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["user"]["full_name"] == "Login User"

    me = await client.get("/api/v1/auth/me", headers=bearer(body["tokens"]))
    assert me.status_code == 200
    assert me.json()["email"] == "login@example.com"


async def test_login_wrong_password(client, user_factory):
    await user_factory("wrongpw@example.com")
    resp = await client.post(
        "/api/v1/auth/login", json={"email": "wrongpw@example.com", "password": "nope-nope-nope"}
    )
    assert resp.status_code == 401


async def test_me_requires_auth(client):
    resp = await client.get("/api/v1/auth/me")
    assert resp.status_code == 401


async def test_refresh_rotation(client, user_factory):
    data = await user_factory("rotate@example.com")
    old_refresh = data["tokens"]["refresh_token"]

    resp = await client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert resp.status_code == 200, resp.text
    rotated = resp.json()
    assert rotated["access_token"] != data["tokens"]["access_token"]
    assert rotated["refresh_token"] != old_refresh

    # The rotated-out token is revoked: replay must fail.
    replay = await client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert replay.status_code == 401

    # The new pair works end to end.
    me = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {rotated['access_token']}"}
    )
    assert me.status_code == 200
    again = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": rotated["refresh_token"]}
    )
    assert again.status_code == 200


async def test_refresh_rejects_access_token(client, user_factory):
    data = await user_factory("wrongtype@example.com")
    resp = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": data["tokens"]["access_token"]}
    )
    assert resp.status_code == 401


async def test_logout_revokes_refresh_token(client, user_factory):
    data = await user_factory("logout@example.com")
    refresh_token = data["tokens"]["refresh_token"]

    resp = await client.post("/api/v1/auth/logout", json={"refresh_token": refresh_token})
    assert resp.status_code == 204

    reuse = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert reuse.status_code == 401

    # Logout is idempotent.
    again = await client.post("/api/v1/auth/logout", json={"refresh_token": refresh_token})
    assert again.status_code == 204


async def test_accept_invite_flow(client, user_factory):
    owner = await user_factory("inv-owner@example.com", organization_name="Invite Org")
    await upgrade_to_standard(client, owner["tokens"])
    orgs = (await client.get("/api/v1/orgs", headers=bearer(owner["tokens"]))).json()
    org_id = orgs["items"][0]["id"]

    invite = await client.post(
        f"/api/v1/orgs/{org_id}/invitations",
        json={"email": "invitee@example.com", "role": "member"},
        headers=bearer(owner["tokens"]),
    )
    assert invite.status_code == 201, invite.text
    token = invite.json()["invite_token"]

    accept = await client.post(
        "/api/v1/auth/accept-invite",
        json={"token": token, "password": DEFAULT_PASSWORD, "full_name": "Invited User"},
    )
    assert accept.status_code == 201, accept.text
    invitee = accept.json()
    assert invitee["user"]["email"] == "invitee@example.com"

    # The invitee now belongs to the org.
    orgs = await client.get("/api/v1/orgs", headers=bearer(invitee["tokens"]))
    assert orgs.json()["total"] == 1
    assert orgs.json()["items"][0]["id"] == org_id

    # The token is single-use.
    replay = await client.post(
        "/api/v1/auth/accept-invite",
        json={"token": token, "password": DEFAULT_PASSWORD, "full_name": "Replay"},
    )
    assert replay.status_code == 400
