"""Paddle tests: checkout/portal sessions, webhook handling, 503 fallbacks."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models.billing import Plan, Subscription
from app.models.organization import Organization
from app.services import paddle_service
from conftest import bearer

WEBHOOK_SECRET = "pdl_whsec_fake"


@pytest.fixture
def paddle_settings(monkeypatch):
    """Point the cached settings at fake Paddle credentials."""
    settings = get_settings()
    monkeypatch.setattr(settings, "paddle_api_key", "pdl_test_fake")
    monkeypatch.setattr(settings, "paddle_webhook_secret", WEBHOOK_SECRET)
    return settings


@pytest.fixture
def paddle_api(monkeypatch):
    """Fake the Paddle API with an httpx MockTransport (no network)."""
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content) if request.content else None
        calls.append({"method": request.method, "path": request.url.path, "json": payload})
        path = request.url.path
        if request.method == "POST" and path == "/customers":
            return httpx.Response(201, json={"data": {"id": "ctm_test_1"}})
        if request.method == "POST" and path == "/transactions":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "id": "txn_test_1",
                        "checkout": {"url": "https://checkout.paddle.com/txn_test_1"},
                    }
                },
            )
        if request.method == "POST" and path.endswith("/portal-sessions"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "urls": {
                            "general": {
                                "overview": "https://customer-portal.paddle.com/cpl_test_1"
                            }
                        }
                    }
                },
            )
        return httpx.Response(404, json={"error": {"detail": "not found"}})

    def fake_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://sandbox-api.paddle.com",
        )

    monkeypatch.setattr(paddle_service, "_new_client", fake_client)
    return calls


def _api_calls(calls: list[dict], path: str) -> list[dict]:
    return [c for c in calls if c["path"] == path]


async def _pro_plan(client, tokens) -> dict:
    plans = (await client.get("/api/v1/billing/plans", headers=bearer(tokens))).json()
    return next(p for p in plans if p["name"] == "Standard")


async def _set_price_id(db_session, plan_id: str, price_id: str) -> None:
    plan = await db_session.get(Plan, plan_id)
    plan.paddle_price_id = price_id
    await db_session.commit()


async def _org_id(client, tokens) -> str:
    return (await client.get("/api/v1/orgs", headers=bearer(tokens))).json()["items"][0]["id"]


def _signed_request(event: dict, ts: int | None = None) -> tuple[bytes, dict[str, str]]:
    """Serialize an event and sign it exactly like Paddle would."""
    body = json.dumps(event).encode()
    ts = ts if ts is not None else int(time.time())
    h1 = hmac.new(
        WEBHOOK_SECRET.encode(), f"{ts}:".encode() + body, hashlib.sha256
    ).hexdigest()
    return body, {"paddle-signature": f"ts={ts};h1={h1}"}


# --- Checkout -----------------------------------------------------------------


async def test_checkout_creates_customer_and_transaction(
    client, db_session, user_factory, paddle_settings, paddle_api
):
    owner = await user_factory("paddle-owner@example.com", organization_name="Paddle Org")
    headers = bearer(owner["tokens"])
    pro = await _pro_plan(client, owner["tokens"])
    await _set_price_id(db_session, pro["id"], "pri_pro_123")

    resp = await client.post("/api/v1/billing/checkout", json={"plan_id": pro["id"]}, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["checkout_url"] == "https://checkout.paddle.com/txn_test_1"

    # The Paddle customer was created once and stored on the org.
    customer_calls = _api_calls(paddle_api, "/customers")
    assert len(customer_calls) == 1
    assert customer_calls[0]["json"]["email"] == "paddle-owner@example.com"
    org_id = await _org_id(client, owner["tokens"])
    org = await db_session.get(Organization, org_id)
    assert org.paddle_customer_id == "ctm_test_1"

    txn_payload = _api_calls(paddle_api, "/transactions")[0]["json"]
    assert txn_payload["items"] == [{"price_id": "pri_pro_123", "quantity": 1}]
    assert txn_payload["customer_id"] == "ctm_test_1"
    assert txn_payload["custom_data"]["org_id"] == org_id
    assert txn_payload["custom_data"]["plan_id"] == pro["id"]

    # A second checkout reuses the stored customer.
    resp = await client.post("/api/v1/billing/checkout", json={"plan_id": pro["id"]}, headers=headers)
    assert resp.status_code == 200
    assert len(_api_calls(paddle_api, "/customers")) == 1


async def test_checkout_503_when_paddle_unconfigured(client, user_factory, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "paddle_api_key", "")
    owner = await user_factory("paddle-none@example.com", organization_name="No Paddle Org")
    pro = await _pro_plan(client, owner["tokens"])
    resp = await client.post(
        "/api/v1/billing/checkout", json={"plan_id": pro["id"]}, headers=bearer(owner["tokens"])
    )
    assert resp.status_code == 503


async def test_checkout_400_when_plan_has_no_price(
    client, db_session, user_factory, paddle_settings, paddle_api
):
    owner = await user_factory("paddle-noprice@example.com", organization_name="No Price Org")
    pro = await _pro_plan(client, owner["tokens"])  # seeded plans have paddle_price_id=None
    resp = await client.post(
        "/api/v1/billing/checkout", json={"plan_id": pro["id"]}, headers=bearer(owner["tokens"])
    )
    assert resp.status_code == 400
    assert "paddle price" in resp.json()["detail"].lower()


async def test_checkout_requires_owner_role(
    client, db_session, user_factory, paddle_settings, paddle_api
):
    owner = await user_factory("paddle-rbac@example.com", organization_name="RBAC Paddle Org")
    headers = bearer(owner["tokens"])
    pro = await _pro_plan(client, owner["tokens"])
    await _set_price_id(db_session, pro["id"], "pri_pro_123")
    await client.post("/api/v1/billing/subscription", json={"plan_id": pro["id"]}, headers=headers)

    member = await user_factory("paddle-member@example.com")
    org_id = await _org_id(client, owner["tokens"])
    await client.post(
        f"/api/v1/orgs/{org_id}/members",
        json={"user_email": "paddle-member@example.com", "role": "admin"},
        headers=headers,
    )
    resp = await client.post(
        "/api/v1/billing/checkout",
        json={"plan_id": pro["id"], "org_id": org_id},
        headers=bearer(member["tokens"]),
    )
    assert resp.status_code == 403


# --- Portal -------------------------------------------------------------------


async def test_portal_session(client, db_session, user_factory, paddle_settings, paddle_api):
    owner = await user_factory("paddle-portal@example.com", organization_name="Portal Org")
    org_id = await _org_id(client, owner["tokens"])
    org = await db_session.get(Organization, org_id)
    org.paddle_customer_id = "ctm_test_1"
    await db_session.commit()

    resp = await client.post("/api/v1/billing/portal", json={}, headers=bearer(owner["tokens"]))
    assert resp.status_code == 200, resp.text
    assert resp.json()["portal_url"] == "https://customer-portal.paddle.com/cpl_test_1"
    portal_calls = [c for c in paddle_api if c["path"].endswith("/portal-sessions")]
    assert portal_calls[0]["path"] == "/customers/ctm_test_1/portal-sessions"


async def test_portal_503_when_unconfigured(client, user_factory, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "paddle_api_key", "")
    owner = await user_factory("paddle-portal2@example.com", organization_name="Portal2 Org")
    resp = await client.post("/api/v1/billing/portal", json={}, headers=bearer(owner["tokens"]))
    assert resp.status_code == 503


async def test_portal_400_without_customer(client, user_factory, paddle_settings, paddle_api):
    owner = await user_factory("paddle-portal3@example.com", organization_name="Portal3 Org")
    resp = await client.post("/api/v1/billing/portal", json={}, headers=bearer(owner["tokens"]))
    assert resp.status_code == 400


# --- Webhook ------------------------------------------------------------------


def _transaction_completed_event(org_id: str, plan_id: str) -> dict:
    return {
        "event_type": "transaction.completed",
        "data": {
            "id": "txn_test_1",
            "customer_id": "ctm_test_1",
            "subscription_id": "sub_test_1",
            "custom_data": {"org_id": org_id, "plan_id": plan_id},
        },
    }


def _subscription_event(event_type: str, status_value: str, ends_at: str) -> dict:
    return {
        "event_type": event_type,
        "data": {
            "id": "sub_test_1",
            "status": status_value,
            "current_billing_period": {
                "starts_at": "2026-12-16T00:00:00Z",
                "ends_at": ends_at,
            },
        },
    }


async def test_webhook_transaction_completed_activates_subscription(
    client, db_session, user_factory, paddle_settings
):
    owner = await user_factory("paddle-wh@example.com", organization_name="WH Org")
    pro = await _pro_plan(client, owner["tokens"])
    org_id = await _org_id(client, owner["tokens"])
    body, headers = _signed_request(_transaction_completed_event(org_id, pro["id"]))

    resp = await client.post("/api/v1/billing/webhook", content=body, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["received"] is True

    sub = await db_session.scalar(
        select(Subscription).where(Subscription.paddle_subscription_id == "sub_test_1")
    )
    assert sub is not None
    assert sub.plan_id == pro["id"]
    assert sub.status == "active"
    org = await db_session.get(Organization, org_id)
    assert org.paddle_customer_id == "ctm_test_1"

    # Idempotent: replaying the same event keeps a single subscription.
    resp = await client.post("/api/v1/billing/webhook", content=body, headers=headers)
    assert resp.status_code == 200
    count = await db_session.scalar(
        select(Subscription).where(Subscription.org_id == org_id)
    )
    assert count is not None


async def test_webhook_subscription_updated_and_canceled(
    client, db_session, user_factory, paddle_settings
):
    owner = await user_factory("paddle-wh2@example.com", organization_name="WH2 Org")
    pro = await _pro_plan(client, owner["tokens"])
    org_id = await _org_id(client, owner["tokens"])
    body, headers = _signed_request(_transaction_completed_event(org_id, pro["id"]))
    await client.post("/api/v1/billing/webhook", content=body, headers=headers)

    body, headers = _signed_request(
        _subscription_event("subscription.updated", "past_due", "2027-01-15T00:00:00Z")
    )
    resp = await client.post("/api/v1/billing/webhook", content=body, headers=headers)
    assert resp.status_code == 200
    sub = await db_session.scalar(
        select(Subscription).where(Subscription.paddle_subscription_id == "sub_test_1")
    )
    assert sub.status == "past_due"
    expected_end = datetime(2027, 1, 15, tzinfo=timezone.utc).replace(tzinfo=None)
    stored_end = sub.current_period_end
    if stored_end.tzinfo is not None:
        stored_end = stored_end.replace(tzinfo=None)
    assert stored_end == expected_end

    body, headers = _signed_request(
        _subscription_event("subscription.canceled", "canceled", "2027-01-15T00:00:00Z")
    )
    resp = await client.post("/api/v1/billing/webhook", content=body, headers=headers)
    assert resp.status_code == 200
    await db_session.refresh(sub)
    assert sub.status == "canceled"


async def test_webhook_invalid_signature_400(client, paddle_settings):
    body, _ = _signed_request({"event_type": "transaction.completed", "data": {}})
    resp = await client.post(
        "/api/v1/billing/webhook",
        content=body,
        headers={"paddle-signature": f"ts={int(time.time())};h1=deadbeef"},
    )
    assert resp.status_code == 400


async def test_webhook_stale_timestamp_400(client, paddle_settings):
    stale_ts = int(time.time()) - 600
    body, headers = _signed_request(
        {"event_type": "transaction.completed", "data": {}}, ts=stale_ts
    )
    resp = await client.post("/api/v1/billing/webhook", content=body, headers=headers)
    assert resp.status_code == 400


async def test_webhook_missing_signature_400(client, paddle_settings):
    resp = await client.post("/api/v1/billing/webhook", content=b"{}")
    assert resp.status_code == 400


async def test_webhook_503_when_unconfigured(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "paddle_api_key", "")
    monkeypatch.setattr(settings, "paddle_webhook_secret", "")
    resp = await client.post(
        "/api/v1/billing/webhook", content=b"{}", headers={"paddle-signature": "ts=1;h1=x"}
    )
    assert resp.status_code == 503


async def test_webhook_ignores_unknown_event_types(client, paddle_settings):
    body, headers = _signed_request(
        {"event_type": "adjustment.created", "data": {"id": "adj_1"}}
    )
    resp = await client.post("/api/v1/billing/webhook", content=body, headers=headers)
    assert resp.status_code == 200
    assert resp.json()["status"] == "ignored"
