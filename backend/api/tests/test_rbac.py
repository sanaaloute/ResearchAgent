"""RBAC tests: org role matrix, workspace escalation, last-owner, superadmin."""
from __future__ import annotations

import pytest
from conftest import bearer, upgrade_to_standard
from sqlalchemy import select

from app.models.user import User


@pytest.fixture
async def org_setup(client, user_factory):
    """An org on the Standard plan with owner/member/viewer accounts and headers."""
    owner = await user_factory("rbac-owner@example.com", organization_name="RBAC Org")
    await upgrade_to_standard(client, owner["tokens"])
    org_id = (await client.get("/api/v1/orgs", headers=bearer(owner["tokens"]))).json()["items"][0]["id"]

    member = await user_factory("rbac-member@example.com")
    viewer = await user_factory("rbac-viewer@example.com")
    outsider = await user_factory("rbac-outsider@example.com")

    for account, role in ((member, "member"), (viewer, "viewer")):
        resp = await client.post(
            f"/api/v1/orgs/{org_id}/members",
            json={"user_email": account["user"]["email"], "role": role},
            headers=bearer(owner["tokens"]),
        )
        assert resp.status_code == 201, resp.text

    return {
        "org_id": org_id,
        "owner": owner,
        "member": member,
        "viewer": viewer,
        "outsider": outsider,
    }


async def test_member_cannot_manage_org(client, org_setup):
    org_id = org_setup["org_id"]
    headers = bearer(org_setup["member"]["tokens"])

    patch = await client.patch(f"/api/v1/orgs/{org_id}", json={"name": "Hacked"}, headers=headers)
    assert patch.status_code == 403

    add = await client.post(
        f"/api/v1/orgs/{org_id}/members",
        json={"user_email": "rbac-outsider@example.com", "role": "member"},
        headers=headers,
    )
    assert add.status_code == 403

    # ...but can still read.
    read = await client.get(f"/api/v1/orgs/{org_id}", headers=headers)
    assert read.status_code == 200


async def test_viewer_is_read_only(client, org_setup):
    org_id = org_setup["org_id"]
    headers = bearer(org_setup["viewer"]["tokens"])

    read = await client.get(f"/api/v1/orgs/{org_id}/members", headers=headers)
    assert read.status_code == 200
    assert read.json()["total"] == 3

    patch = await client.patch(f"/api/v1/orgs/{org_id}", json={"name": "Nope"}, headers=headers)
    assert patch.status_code == 403

    create_ws = await client.post(
        "/api/v1/workspaces", json={"org_id": org_id, "name": "Viewer WS"}, headers=headers
    )
    assert create_ws.status_code == 403


async def test_outsider_has_no_access(client, org_setup):
    org_id = org_setup["org_id"]
    headers = bearer(org_setup["outsider"]["tokens"])
    resp = await client.get(f"/api/v1/orgs/{org_id}", headers=headers)
    assert resp.status_code == 403


async def test_workspace_role_escalation(client, org_setup):
    org_id = org_setup["org_id"]
    owner_headers = bearer(org_setup["owner"]["tokens"])
    member_headers = bearer(org_setup["member"]["tokens"])
    viewer_headers = bearer(org_setup["viewer"]["tokens"])

    # A member may create a workspace and becomes its owner.
    created = await client.post(
        "/api/v1/workspaces", json={"org_id": org_id, "name": "Team WS"}, headers=member_headers
    )
    assert created.status_code == 201, created.text
    ws_id = created.json()["id"]

    # The org viewer only has implicit viewer access: no writes.
    patch = await client.patch(f"/api/v1/workspaces/{ws_id}", json={"name": "X"}, headers=viewer_headers)
    assert patch.status_code == 403

    # Explicit editor membership is still below the owner-only manage permission.
    viewer_id = org_setup["viewer"]["user"]["id"]
    add = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"user_id": viewer_id, "role": "editor"},
        headers=member_headers,
    )
    assert add.status_code == 201, add.text
    patch = await client.patch(f"/api/v1/workspaces/{ws_id}", json={"name": "X"}, headers=viewer_headers)
    assert patch.status_code == 403

    # Escalation to workspace owner unlocks management.
    owners = await client.get(f"/api/v1/workspaces/{ws_id}/members", headers=member_headers)
    assert owners.status_code == 200
    remove = await client.delete(f"/api/v1/workspaces/{ws_id}/members/{viewer_id}", headers=member_headers)
    assert remove.status_code == 204
    add = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"user_id": viewer_id, "role": "owner"},
        headers=member_headers,
    )
    assert add.status_code == 201
    patch = await client.patch(
        f"/api/v1/workspaces/{ws_id}", json={"name": "Escalated"}, headers=viewer_headers
    )
    assert patch.status_code == 200
    assert patch.json()["name"] == "Escalated"

    # The org owner implicitly manages any workspace in the org.
    patch = await client.patch(
        f"/api/v1/workspaces/{ws_id}", json={"name": "Org Owner Override"}, headers=owner_headers
    )
    assert patch.status_code == 200


async def test_last_owner_protection(client, org_setup):
    org_id = org_setup["org_id"]
    owner = org_setup["owner"]
    headers = bearer(owner["tokens"])

    demote = await client.patch(
        f"/api/v1/orgs/{org_id}/members/{owner['user']['id']}",
        json={"role": "member"},
        headers=headers,
    )
    assert demote.status_code == 400

    remove = await client.delete(
        f"/api/v1/orgs/{org_id}/members/{owner['user']['id']}", headers=headers
    )
    assert remove.status_code == 400

    # With a second owner in place, demotion is allowed.
    member_id = org_setup["member"]["user"]["id"]
    promote = await client.patch(
        f"/api/v1/orgs/{org_id}/members/{member_id}", json={"role": "owner"}, headers=headers
    )
    assert promote.status_code == 200, promote.text
    demote = await client.patch(
        f"/api/v1/orgs/{org_id}/members/{owner['user']['id']}",
        json={"role": "member"},
        headers=headers,
    )
    assert demote.status_code == 200


async def test_superadmin_bypasses_membership(client, org_setup, user_factory, db_session):
    admin = await user_factory("root@example.com")
    user = await db_session.scalar(select(User).where(User.email == "root@example.com"))
    user.is_superadmin = True
    await db_session.commit()

    org_id = org_setup["org_id"]
    headers = bearer(admin["tokens"])

    read = await client.get(f"/api/v1/orgs/{org_id}", headers=headers)
    assert read.status_code == 200

    patch = await client.patch(
        f"/api/v1/orgs/{org_id}", json={"name": "Admin Renamed"}, headers=headers
    )
    assert patch.status_code == 200
    assert patch.json()["name"] == "Admin Renamed"

    members = await client.get(f"/api/v1/orgs/{org_id}/members", headers=headers)
    assert members.status_code == 200


async def test_non_superadmin_cannot_use_admin_panel(client, org_setup):
    headers = bearer(org_setup["owner"]["tokens"])
    resp = await client.get("/api/v1/admin/users", headers=headers)
    assert resp.status_code == 403
