"""Billing tests: plans, subscription lifecycle, plan changes, usage."""
from __future__ import annotations

from conftest import bearer


async def test_list_plans(client, user_factory):
    user = await user_factory("bill-plans@example.com")
    resp = await client.get("/api/v1/billing/plans", headers=bearer(user["tokens"]))
    assert resp.status_code == 200, resp.text
    plans = resp.json()
    assert [p["name"] for p in plans] == ["Basic", "Standard", "Professional"]
    basic = plans[0]
    assert basic["price_monthly"] == 0
    assert set(basic["quotas"]) == {
        "documents",
        "storage_mb",
        "research_runs_monthly",
        "tokens_monthly",
        "seats",
    }
    # Professional is unlimited across the board.
    assert all(value is None for value in plans[-1]["quotas"].values())


async def test_default_basic_subscription_on_org_creation(client, user_factory):
    owner = await user_factory("bill-owner@example.com", organization_name="Bill Org")
    resp = await client.get("/api/v1/billing/subscription", headers=bearer(owner["tokens"]))
    assert resp.status_code == 200, resp.text
    sub = resp.json()
    assert sub["plan_name"] == "Basic"
    assert sub["status"] == "active"
    assert sub["current_period_start"] and sub["current_period_end"]


async def test_change_plan(client, user_factory):
    owner = await user_factory("bill-change@example.com", organization_name="Change Org")
    headers = bearer(owner["tokens"])
    plans = (await client.get("/api/v1/billing/plans", headers=headers)).json()
    standard = next(p for p in plans if p["name"] == "Standard")

    resp = await client.post(
        "/api/v1/billing/subscription", json={"plan_id": standard["id"]}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    sub = resp.json()
    assert sub["plan_name"] == "Standard"
    assert sub["plan_id"] == standard["id"]
    assert sub["current_period_start"] <= sub["current_period_end"]


async def test_change_plan_unknown_plan_404(client, user_factory):
    owner = await user_factory("bill-404@example.com", organization_name="404 Org")
    resp = await client.post(
        "/api/v1/billing/subscription",
        json={"plan_id": "00000000-0000-0000-0000-000000000000"},
        headers=bearer(owner["tokens"]),
    )
    assert resp.status_code == 404


async def test_member_cannot_change_plan(client, user_factory):
    owner = await user_factory("bill-owner2@example.com", organization_name="RBAC Bill Org")
    headers = bearer(owner["tokens"])
    plans = (await client.get("/api/v1/billing/plans", headers=headers)).json()
    standard = next(p for p in plans if p["name"] == "Standard")
    # Upgrade first so a second member fits within the seats quota.
    await client.post("/api/v1/billing/subscription", json={"plan_id": standard["id"]}, headers=headers)

    member = await user_factory("bill-member@example.com")
    org_id = (await client.get("/api/v1/orgs", headers=headers)).json()["items"][0]["id"]
    await client.post(
        f"/api/v1/orgs/{org_id}/members",
        json={"user_email": "bill-member@example.com", "role": "admin"},
        headers=headers,
    )
    resp = await client.post(
        "/api/v1/billing/subscription",
        json={"plan_id": standard["id"], "org_id": org_id},
        headers=bearer(member["tokens"]),
    )
    assert resp.status_code == 403  # manage_billing is owner-only, even for admins


async def test_usage_endpoint(client, user_factory):
    owner = await user_factory("bill-usage@example.com", organization_name="Usage Org")
    headers = bearer(owner["tokens"])
    org_id = (await client.get("/api/v1/orgs", headers=headers)).json()["items"][0]["id"]

    resp = await client.get("/api/v1/billing/usage", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["org_id"] == org_id
    assert body["plan"] == "Basic"
    assert len(body["period"]) == 7
    usage = body["usage"]
    assert set(usage) == {"documents", "storage_mb", "research_runs_monthly", "tokens_monthly", "seats"}
    # The founder occupies one seat out of the Basic plan's single seat.
    assert usage["seats"] == {"used": 1, "limit": 1}
    assert usage["documents"]["used"] == 0
    assert usage["documents"]["limit"] == 20


async def test_billing_requires_auth(client):
    assert (await client.get("/api/v1/billing/plans")).status_code == 401
    assert (await client.get("/api/v1/billing/usage")).status_code == 401
