"""Usage metering and plan-quota enforcement."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.models.billing import Plan, Subscription
from app.models.ops import UsageRecord

logger = structlog.get_logger(__name__)

# Maps usage kinds to the keys used in plan quota dicts.
USAGE_KINDS = ("documents", "storage_mb", "research_runs_monthly", "tokens_monthly", "seats")


class QuotaExceeded(Exception):
    """Raised when an organization has exhausted a plan quota."""

    def __init__(self, org_id: str, kind: str, used: int, limit: int) -> None:
        self.org_id = org_id
        self.kind = kind
        self.used = used
        self.limit = limit
        super().__init__(
            f"quota exceeded for org {org_id}: {kind} used {used}/{limit}"
        )


def current_period() -> str:
    """Current billing period as a ``YYYY-MM`` string (UTC)."""
    return datetime.now(timezone.utc).strftime("%Y-%m")


async def record_usage(
    db: AsyncSession,
    *,
    org_id: str,
    user_id: str | None,
    kind: str,
    amount: int = 1,
    extra: dict[str, Any] | None = None,
) -> UsageRecord:
    """Record a metered usage event for the current period (flushed, not committed)."""
    record = UsageRecord(
        org_id=org_id,
        user_id=user_id,
        kind=kind,
        amount=amount,
        period=current_period(),
        extra=extra or {},
    )
    db.add(record)
    await db.flush()
    return record


async def get_usage(db: AsyncSession, org_id: str, kind: str, period: str | None = None) -> int:
    """Total recorded usage for an org/kind in a period (default: current)."""
    total = await db.scalar(
        select(func.coalesce(func.sum(UsageRecord.amount), 0)).where(
            UsageRecord.org_id == org_id,
            UsageRecord.kind == kind,
            UsageRecord.period == (period or current_period()),
        )
    )
    return int(total or 0)


async def get_org_plan(db: AsyncSession, org_id: str) -> Plan | None:
    """The plan attached to the organization's latest active-ish subscription."""
    return await db.scalar(
        select(Plan)
        .join(Subscription, Subscription.plan_id == Plan.id)
        .where(
            Subscription.org_id == org_id,
            Subscription.status.in_(("active", "trialing", "past_due")),
        )
        .order_by(Subscription.created_at.desc())
        .limit(1)
    )


async def lock_org_subscription(db: AsyncSession, org_id: str) -> None:
    """Take a row lock on the organization's latest active-ish subscription.

    Serializes concurrent quota check-then-record sequences for the same org
    within their transactions: the second request blocks here until the first
    commits, then reads the updated usage. A no-op on dialects without row
    locks (e.g. SQLite in tests). Callers without any subscription simply
    lock nothing — a missing plan already means unlimited.
    """
    await db.execute(
        select(Subscription.id)
        .where(
            Subscription.org_id == org_id,
            Subscription.status.in_(("active", "trialing", "past_due")),
        )
        .order_by(Subscription.created_at.desc())
        .limit(1)
        .with_for_update()
    )


async def check_quota(
    db: AsyncSession, org_id: str, kind: str, amount: int = 1
) -> None:
    """Raise :class:`QuotaExceeded` if consuming ``amount`` of ``kind``
    would exceed the organization's plan quota for the current period.

    A quota value of ``None`` (or a missing subscription/plan) means
    unlimited — enforcement is skipped rather than blocking the tenant.
    """
    if kind not in USAGE_KINDS:
        raise KeyError(f"unknown usage kind: {kind!r}")
    await lock_org_subscription(db, org_id)
    plan = await get_org_plan(db, org_id)
    if plan is None:
        logger.warning("quota_check_no_plan", org_id=org_id, kind=kind)
        return
    limit = plan.quotas.get(kind)
    if limit is None:
        return  # unlimited
    used = await get_usage(db, org_id, kind)
    if used + amount > int(limit):
        raise QuotaExceeded(org_id, kind, used, int(limit))


# ---------------------------------------------------------------------------
# Synchronous variants for Celery workers (the API layer uses the async ones).
# ---------------------------------------------------------------------------


def record_usage_sync(
    db: "Session",
    *,
    org_id: str,
    user_id: str | None,
    kind: str,
    amount: int = 1,
    extra: dict[str, Any] | None = None,
) -> UsageRecord:
    """Sync twin of :func:`record_usage` for worker processes."""
    if kind not in USAGE_KINDS:
        raise KeyError(f"unknown usage kind: {kind!r}")
    record = UsageRecord(
        org_id=org_id,
        user_id=user_id,
        kind=kind,
        amount=amount,
        period=current_period(),
        extra=extra or {},
    )
    db.add(record)
    db.flush()
    return record
