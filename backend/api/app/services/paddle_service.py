"""Paddle Billing integration: checkout transactions, customer portal, webhooks.

All Paddle API calls go through plain ``httpx`` (no Paddle SDK). Failures
surface as typed :class:`PaddleError` subclasses — never raw HTTP exceptions —
so the router can map them to clean HTTP responses. When Paddle is not
configured (no API key), :class:`PaddleNotConfigured` is raised and endpoints
answer 503 while the internal plan-change flow stays available as a fallback.

Checkout returns the transaction's hosted ``checkout.url`` (requires checkout
to be enabled on the Paddle account); reconciliation happens via
``custom_data`` (``org_id``/``plan_id``) echoed back on webhook events. Paddle
has no per-transaction success/cancel URL fields — the post-checkout redirect
is configured in the dashboard checkout settings — so the configured URLs are
carried in ``custom_data`` for traceability only.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.billing import Plan, Subscription
from app.models.organization import Organization

logger = structlog.get_logger(__name__)

_ACTIVE_STATUSES = ("active", "trialing", "past_due")

_API_BASES = {
    "sandbox": "https://sandbox-api.paddle.com",
    "live": "https://api.paddle.com",
}
_TIMEOUT_SECONDS = 15.0
# Reject webhook signatures whose timestamp is more than 5 minutes old.
_WEBHOOK_TOLERANCE_SECONDS = 300


class PaddleError(Exception):
    """Base class for all Paddle integration failures."""


class PaddleNotConfigured(PaddleError):
    """Paddle is not configured (no API key)."""


class PaddleSignatureError(PaddleError):
    """The webhook signature did not verify against the configured secret."""


def _api_base() -> str:
    return _API_BASES[get_settings().paddle_environment]


def _new_client() -> httpx.AsyncClient:
    """Build the Paddle API client (seam for tests to fake the transport)."""
    settings = get_settings()
    return httpx.AsyncClient(
        base_url=_api_base(),
        headers={"Authorization": f"Bearer {settings.paddle_api_key}"},
        timeout=_TIMEOUT_SECONDS,
    )


async def _api(method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Call the Paddle API and return the response's ``data`` object."""
    settings = get_settings()
    if not settings.paddle_configured:
        raise PaddleNotConfigured(
            "Paddle is not configured; set API_PADDLE_API_KEY to enable checkout"
        )
    async with _new_client() as client:
        try:
            response = await client.request(method, path, json=payload)
        except httpx.HTTPError as exc:
            raise PaddleError(f"Paddle API request failed: {exc}") from exc
    if response.status_code >= 400:
        raise PaddleError(f"Paddle API error {response.status_code}: {response.text[:200]}")
    data = response.json().get("data")
    return data if isinstance(data, dict) else {}


async def _ensure_customer(db: AsyncSession, org: Organization, email: str) -> str:
    """Return the org's Paddle customer id, creating the customer on demand."""
    if org.paddle_customer_id:
        return org.paddle_customer_id
    customer = await _api(
        "POST",
        "/customers",
        {
            "email": email,
            "name": org.name,
            "custom_data": {"org_id": org.id, "org_slug": org.slug},
        },
    )
    customer_id = customer.get("id")
    if not customer_id:
        raise PaddleError("Paddle did not return a customer id")
    org.paddle_customer_id = customer_id
    await db.flush()
    logger.info("paddle_customer_created", org_id=org.id, customer_id=customer_id)
    return customer_id


async def create_checkout_session(
    db: AsyncSession,
    org: Organization,
    plan: Plan,
    *,
    email: str,
    success_url: str | None = None,
    cancel_url: str | None = None,
) -> str:
    """Create a Paddle transaction; return its hosted checkout URL.

    Requires checkout to be enabled on the Paddle account, otherwise Paddle
    returns no ``checkout.url``.
    """
    settings = get_settings()
    if not settings.paddle_configured:
        raise PaddleNotConfigured(
            "Paddle is not configured; set API_PADDLE_API_KEY to enable checkout"
        )
    if not plan.paddle_price_id:
        raise PaddleError(
            f"plan {plan.name!r} is not linked to a Paddle price; set its paddle_price_id"
        )
    customer_id = await _ensure_customer(db, org, email)
    transaction = await _api(
        "POST",
        "/transactions",
        {
            "items": [{"price_id": plan.paddle_price_id, "quantity": 1}],
            "customer_id": customer_id,
            "custom_data": {
                "org_id": org.id,
                "plan_id": plan.id,
                "success_url": success_url or settings.paddle_success_url,
                "cancel_url": cancel_url or settings.paddle_cancel_url,
            },
        },
    )
    checkout_url = (transaction.get("checkout") or {}).get("url")
    if not checkout_url:
        raise PaddleError(
            "Paddle did not return a checkout URL; enable checkout on the Paddle account"
        )
    logger.info(
        "paddle_checkout_created", org_id=org.id, plan_id=plan.id, transaction_id=transaction.get("id")
    )
    return checkout_url


async def create_portal_session(db: AsyncSession, org: Organization) -> str:
    """Create a Paddle customer portal session; return its URL."""
    if not org.paddle_customer_id:
        raise PaddleError("organization has no Paddle customer; start a checkout first")
    session = await _api(
        "POST", f"/customers/{org.paddle_customer_id}/portal-sessions", {}
    )
    portal_url = ((session.get("urls") or {}).get("general") or {}).get("overview")
    if not portal_url:
        raise PaddleError("Paddle did not return a customer portal URL")
    return portal_url


async def _activate_from_transaction(db: AsyncSession, transaction: dict[str, Any]) -> None:
    """Apply a ``transaction.completed`` event to our subscription row."""
    custom_data = transaction.get("custom_data") or {}
    org_id = custom_data.get("org_id")
    plan_id = custom_data.get("plan_id")
    if not org_id or not plan_id:
        logger.warning("paddle_checkout_missing_custom_data", transaction_id=transaction.get("id"))
        return
    org = await db.get(Organization, org_id)
    plan = await db.get(Plan, plan_id)
    if org is None or plan is None:
        logger.warning("paddle_checkout_unknown_target", org_id=org_id, plan_id=plan_id)
        return
    customer_id = transaction.get("customer_id")
    if customer_id and not org.paddle_customer_id:
        org.paddle_customer_id = customer_id

    subscription = await db.scalar(
        select(Subscription)
        .where(Subscription.org_id == org.id, Subscription.status.in_(_ACTIVE_STATUSES))
        .order_by(Subscription.created_at.desc())
        .limit(1)
    )
    now = datetime.now(timezone.utc)
    if subscription is None:
        subscription = Subscription(
            org_id=org.id,
            plan_id=plan.id,
            status="active",
            current_period_start=now,
            current_period_end=now + timedelta(days=30),
        )
        db.add(subscription)
    subscription.plan_id = plan.id
    subscription.status = "active"
    paddle_sub_id = transaction.get("subscription_id")
    if paddle_sub_id:
        subscription.paddle_subscription_id = paddle_sub_id
    await db.flush()
    logger.info(
        "paddle_subscription_activated",
        org_id=org.id,
        plan_id=plan.id,
        paddle_subscription_id=paddle_sub_id,
    )


def _iso_to_dt(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


async def _sync_subscription(db: AsyncSession, paddle_sub: dict[str, Any]) -> None:
    """Sync status + period end from a ``subscription.*`` event."""
    paddle_sub_id = paddle_sub.get("id")
    if not paddle_sub_id:
        return
    subscription = await db.scalar(
        select(Subscription).where(Subscription.paddle_subscription_id == paddle_sub_id)
    )
    if subscription is None:
        logger.warning("paddle_subscription_unknown", paddle_subscription_id=paddle_sub_id)
        return
    status_value = paddle_sub.get("status")
    if status_value:
        # Paddle statuses map 1:1 onto ours except the "canceled" ending.
        subscription.status = "canceled" if status_value == "canceled" else status_value
    period = paddle_sub.get("current_billing_period") or {}
    period_end = _iso_to_dt(period.get("ends_at"))
    if period_end is not None:
        subscription.current_period_end = period_end
    period_start = _iso_to_dt(period.get("starts_at"))
    if period_start is not None:
        subscription.current_period_start = period_start
    await db.flush()
    logger.info(
        "paddle_subscription_synced",
        paddle_subscription_id=paddle_sub_id,
        status=subscription.status,
    )


def _verify_signature(payload: bytes, signature: str, secret: str) -> None:
    """Verify a ``Paddle-Signature`` header (``ts=...;h1=...``).

    ``h1`` is the hex HMAC-SHA256 of ``f"{ts}:{body}"`` keyed by the webhook
    secret; timestamps older than 5 minutes are rejected as replays.
    """
    parts: dict[str, str] = {}
    for pair in signature.split(";"):
        key, sep, value = pair.partition("=")
        if sep:
            parts[key.strip()] = value.strip()
    ts, h1 = parts.get("ts"), parts.get("h1")
    if not ts or not h1:
        raise PaddleSignatureError("malformed Paddle-Signature header")
    if not ts.isdigit() or abs(time.time() - int(ts)) > _WEBHOOK_TOLERANCE_SECONDS:
        raise PaddleSignatureError("stale webhook timestamp")
    expected = hmac.new(
        secret.encode(), ts.encode() + b":" + payload, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, h1):
        raise PaddleSignatureError("invalid webhook signature")


async def handle_webhook(db: AsyncSession, payload: bytes, signature: str) -> dict[str, Any]:
    """Verify and apply a Paddle webhook event; idempotent by design.

    Returns a small dict describing the outcome (``{"status": ...}``).
    """
    settings = get_settings()
    if not settings.paddle_webhook_configured:
        raise PaddleNotConfigured(
            "Paddle webhooks are not configured; set API_PADDLE_API_KEY "
            "and API_PADDLE_WEBHOOK_SECRET"
        )
    _verify_signature(payload, signature, settings.paddle_webhook_secret)
    try:
        event = json.loads(payload)
    except ValueError as exc:
        raise PaddleError(f"invalid webhook payload: {exc}") from exc

    event_type: str = event.get("event_type", "")
    data = event.get("data") or {}

    if event_type == "transaction.completed":
        await _activate_from_transaction(db, data)
    elif event_type in ("subscription.updated", "subscription.canceled"):
        await _sync_subscription(db, data)
    else:
        logger.info("paddle_event_ignored", type=event_type)
        return {"status": "ignored", "type": event_type}
    return {"status": "processed", "type": event_type}
