"""Workspace CRUD and membership tests."""
from __future__ import annotations

from conftest import bearer, upgrade_to_standard

import pytest


@pytest.fixture
async def org_and_owner(client, user_factory):
    owner = await user_factory("ws-owner@example.com", organization_name="WS Org")
    await upgrade_to_standard(client, owner["tokens"])
    org_id = (await client.get("/api/v1/orgs", headers=bearer(owner["tokens"]))).json()["items"][0]["id"]
    return owner, org_id


async def test_create_list_get_workspace(client, org_and_owner):
    owner, org_id = org_and_owner
    headers = bearer(owner["tokens"])

    created = await client.post(
        "/api/v1/workspaces",
        json={"org_id": org_id, "name": "Research", "description": "Deep dives"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    ws = created.json()
    assert ws["org_id"] == org_id
    assert ws["description"] == "Deep dives"

    listing = await client.get(f"/api/v1/workspaces?org_id={org_id}", headers=headers)
    assert listing.status_code == 200
    names = {w["name"] for w in listing.json()["items"]}
    assert names == {"General", "Research"}

    fetched = await client.get(f"/api/v1/workspaces/{ws['id']}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Research"


async def test_creator_becomes_workspace_owner(client, org_and_owner):
    owner, org_id = org_and_owner
    headers = bearer(owner["tokens"])
    created = await client.post(
        "/api/v1/workspaces", json={"org_id": org_id, "name": "Owned"}, headers=headers
    )
    ws_id = created.json()["id"]
    members = await client.get(f"/api/v1/workspaces/{ws_id}/members", headers=headers)
    assert members.status_code == 200
    assert len(members.json()) == 1
    entry = members.json()[0]
    assert entry["user_id"] == owner["user"]["id"]
    assert entry["role"] == "owner"


async def test_patch_and_delete_workspace(client, org_and_owner):
    owner, org_id = org_and_owner
    headers = bearer(owner["tokens"])
    created = await client.post(
        "/api/v1/workspaces", json={"org_id": org_id, "name": "Temp"}, headers=headers
    )
    ws_id = created.json()["id"]

    patched = await client.patch(
        f"/api/v1/workspaces/{ws_id}",
        json={"name": "Temp v2", "description": "updated"},
        headers=headers,
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Temp v2"

    deleted = await client.delete(f"/api/v1/workspaces/{ws_id}", headers=headers)
    assert deleted.status_code == 204

    fetched = await client.get(f"/api/v1/workspaces/{ws_id}", headers=headers)
    assert fetched.status_code == 404


async def test_workspace_member_add_and_remove(client, org_and_owner, user_factory):
    owner, org_id = org_and_owner
    headers = bearer(owner["tokens"])
    other = await user_factory("ws-member@example.com")
    await client.post(
        f"/api/v1/orgs/{org_id}/members",
        json={"user_email": "ws-member@example.com", "role": "member"},
        headers=headers,
    )
    created = await client.post(
        "/api/v1/workspaces", json={"org_id": org_id, "name": "Shared"}, headers=headers
    )
    ws_id = created.json()["id"]

    added = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"user_id": other["user"]["id"], "role": "editor"},
        headers=headers,
    )
    assert added.status_code == 201, added.text
    assert added.json()["role"] == "editor"

    duplicate = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"user_id": other["user"]["id"], "role": "editor"},
        headers=headers,
    )
    assert duplicate.status_code == 409

    removed = await client.delete(
        f"/api/v1/workspaces/{ws_id}/members/{other['user']['id']}", headers=headers
    )
    assert removed.status_code == 204


async def test_editor_cannot_manage_workspace(client, org_and_owner, user_factory):
    owner, org_id = org_and_owner
    headers = bearer(owner["tokens"])
    editor = await user_factory("ws-editor@example.com")
    await client.post(
        f"/api/v1/orgs/{org_id}/members",
        json={"user_email": "ws-editor@example.com", "role": "member"},
        headers=headers,
    )
    created = await client.post(
        "/api/v1/workspaces", json={"org_id": org_id, "name": "Locked"}, headers=headers
    )
    ws_id = created.json()["id"]
    await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"user_id": editor["user"]["id"], "role": "editor"},
        headers=headers,
    )

    editor_headers = bearer(editor["tokens"])
    patch = await client.patch(
        f"/api/v1/workspaces/{ws_id}", json={"name": "Nope"}, headers=editor_headers
    )
    assert patch.status_code == 403
    delete = await client.delete(f"/api/v1/workspaces/{ws_id}", headers=editor_headers)
    assert delete.status_code == 403
    # Editors can still read.
    read = await client.get(f"/api/v1/workspaces/{ws_id}", headers=editor_headers)
    assert read.status_code == 200


async def test_workspace_requires_org_membership_to_create(client, org_and_owner, user_factory):
    _, org_id = org_and_owner
    stranger = await user_factory("ws-stranger@example.com")
    resp = await client.post(
        "/api/v1/workspaces",
        json={"org_id": org_id, "name": "Intruder"},
        headers=bearer(stranger["tokens"]),
    )
    assert resp.status_code == 403


async def test_workspace_member_role_update(client, org_and_owner, user_factory):
    owner, org_id = org_and_owner
    headers = bearer(owner["tokens"])
    other = await user_factory("ws-role@example.com")
    await client.post(
        f"/api/v1/orgs/{org_id}/members",
        json={"user_email": "ws-role@example.com", "role": "member"},
        headers=headers,
    )
    created = await client.post(
        "/api/v1/workspaces", json={"org_id": org_id, "name": "Roles"}, headers=headers
    )
    ws_id = created.json()["id"]
    await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"user_id": other["user"]["id"], "role": "viewer"},
        headers=headers,
    )

    updated = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{other['user']['id']}",
        json={"role": "editor"},
        headers=headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["role"] == "editor"

    # Demoting the only remaining owner is rejected.
    demote = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{owner['user']['id']}",
        json={"role": "viewer"},
        headers=headers,
    )
    assert demote.status_code == 400

    missing = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/nonexistent-user",
        json={"role": "editor"},
        headers=headers,
    )
    assert missing.status_code == 404
