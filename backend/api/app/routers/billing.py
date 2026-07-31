"""Billing routes: plans, the current subscription, plan changes, usage."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.audit import record_audit
from app.core.permissions import org_role_can
from app.core.usage import USAGE_KINDS, current_period, get_org_plan, get_usage
from app.db.session import get_db
from app.deps import get_current_user
from app.models.billing import Plan, Subscription
from app.models.organization import Membership, Organization
from app.models.user import User
from app.schemas.billing import (
    ChangePlanRequest,
    CheckoutRequest,
    CheckoutResponse,
    PlanOut,
    PortalRequest,
    PortalResponse,
    QuotaUsage,
    SubscriptionOut,
    UsageOut,
)
from app.services import paddle_service

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["billing"])

_ACTIVE_STATUSES = ("active", "trialing", "past_due")


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _plan_out(plan: Plan) -> PlanOut:
    return PlanOut(
        id=plan.id,
        name=plan.name,
        price_monthly=plan.price_monthly_cents / 100,
        quotas=plan.quotas,
    )


async def _resolve_org(
    db: AsyncSession, user: User, org_id: str | None
) -> tuple[Organization, str]:
    """Resolve the billing org: explicit ``org_id`` or the user's first one.

    Returns the organization and the caller's effective org role.
    """
    if org_id is not None:
        org = await db.get(Organization, org_id)
        if org is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="organization not found"
            )
        membership = await db.get(Membership, {"user_id": user.id, "org_id": org_id})
        if membership is None:
            if user.is_superadmin:
                return org, "owner"
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="not a member of this organization",
            )
        return org, membership.role
    membership = await db.scalar(
        select(Membership)
        .where(Membership.user_id == user.id)
        .order_by(Membership.created_at)
        .limit(1)
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="no organization found; pass org_id explicitly",
        )
    org = await db.get(Organization, membership.org_id)
    if org is None:  # pragma: no cover - referential integrity
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="organization not found"
        )
    return org, membership.role


async def _current_subscription(db: AsyncSession, org_id: str) -> Subscription | None:
    return await db.scalar(
        select(Subscription)
        .where(Subscription.org_id == org_id, Subscription.status.in_(_ACTIVE_STATUSES))
        .order_by(Subscription.created_at.desc())
        .limit(1)
    )


async def _subscription_out(db: AsyncSession, subscription: Subscription) -> SubscriptionOut:
    plan = await db.get(Plan, subscription.plan_id)
    return SubscriptionOut(
        id=subscription.id,
        org_id=subscription.org_id,
        plan_id=subscription.plan_id,
        plan_name=plan.name if plan else "",
        status=subscription.status,
        current_period_start=subscription.current_period_start,
        current_period_end=subscription.current_period_end,
    )


@router.get("/plans", response_model=list[PlanOut], summary="List available plans")
async def list_plans(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[PlanOut]:
    plans = (
        await db.scalars(select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.price_monthly_cents))
    ).all()
    return [_plan_out(plan) for plan in plans]


@router.get("/subscription", response_model=SubscriptionOut, summary="Current subscription")
async def get_subscription(
    org_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> SubscriptionOut:
    org, _ = await _resolve_org(db, user, org_id)
    subscription = await _current_subscription(db, org.id)
    if subscription is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="no active subscription for this organization",
        )
    return await _subscription_out(db, subscription)


@router.post("/subscription", response_model=SubscriptionOut, summary="Change plan")
async def change_plan(
    payload: ChangePlanRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> SubscriptionOut:
    org, role = await _resolve_org(db, user, payload.org_id)
    if not org_role_can("manage_billing", role, is_superadmin=user.is_superadmin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="only organization owners can manage billing",
        )
    plan = await db.get(Plan, payload.plan_id)
    if plan is None or not plan.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="plan not found")
    now = datetime.now(timezone.utc)
    subscription = await _current_subscription(db, org.id)
    if subscription is None:
        subscription = Subscription(org_id=org.id, plan_id=plan.id, status="active")
        db.add(subscription)
    subscription.plan_id = plan.id
    subscription.status = "active"
    subscription.current_period_start = now
    subscription.current_period_end = now + timedelta(days=30)
    await db.flush()
    await record_audit(
        db,
        org_id=org.id,
        user_id=user.id,
        action="billing.change_plan",
        resource_type="subscription",
        resource_id=subscription.id,
        extra={"plan_id": plan.id, "plan_name": plan.name},
        ip=_client_ip(request),
    )
    await db.commit()
    return await _subscription_out(db, subscription)


# --- Paddle checkout / portal / webhook --------------------------------------


def _require_manage_billing(user: User, role: str) -> None:
    if not org_role_can("manage_billing", role, is_superadmin=user.is_superadmin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="only organization owners can manage billing",
        )


@router.post("/checkout", response_model=CheckoutResponse, summary="Start a Paddle checkout")
async def create_checkout(
    payload: CheckoutRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CheckoutResponse:
    org, role = await _resolve_org(db, user, payload.org_id)
    _require_manage_billing(user, role)
    if not get_settings().paddle_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Paddle is not configured; use POST /billing/subscription instead",
        )
    plan = await db.get(Plan, payload.plan_id)
    if plan is None or not plan.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="plan not found")
    try:
        checkout_url = await paddle_service.create_checkout_session(
            db, org, plan, email=user.email
        )
    except paddle_service.PaddleNotConfigured as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except paddle_service.PaddleError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await record_audit(
        db,
        org_id=org.id,
        user_id=user.id,
        action="billing.checkout",
        resource_type="plan",
        resource_id=plan.id,
        extra={"plan_name": plan.name},
        ip=_client_ip(request),
    )
    await db.commit()
    return CheckoutResponse(checkout_url=checkout_url)


@router.post("/portal", response_model=PortalResponse, summary="Open the Paddle customer portal")
async def create_portal(
    payload: PortalRequest | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PortalResponse:
    org, role = await _resolve_org(db, user, payload.org_id if payload else None)
    _require_manage_billing(user, role)
    if not get_settings().paddle_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Paddle is not configured; no billing portal is available",
        )
    try:
        portal_url = await paddle_service.create_portal_session(db, org)
    except paddle_service.PaddleNotConfigured as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except paddle_service.PaddleError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await db.commit()
    return PortalResponse(portal_url=portal_url)


@router.post("/webhook", summary="Paddle webhook receiver (signature-verified)")
async def paddle_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Unauthenticated endpoint — authenticity comes from the Paddle signature."""
    payload = await request.body()
    signature = request.headers.get("paddle-signature", "")
    if not signature:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="missing paddle-signature header"
        )
    try:
        result = await paddle_service.handle_webhook(db, payload, signature)
    except paddle_service.PaddleNotConfigured as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except paddle_service.PaddleSignatureError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except paddle_service.PaddleError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await db.commit()
    return {"received": True, **result}


@router.get("/usage", response_model=UsageOut, summary="Current-period usage vs quotas")
async def get_current_usage(
    org_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> UsageOut:
    org, _ = await _resolve_org(db, user, org_id)
    plan = await get_org_plan(db, org.id)
    quotas = plan.quotas if plan else {}
    usage: dict[str, QuotaUsage] = {}
    for kind in USAGE_KINDS:
        if kind == "seats":
            # Seats measure concurrent members, not accumulated monthly events.
            used = int(
                await db.scalar(
                    select(func.count())
                    .select_from(Membership)
                    .where(Membership.org_id == org.id)
                )
                or 0
            )
        else:
            used = await get_usage(db, org.id, kind)
        limit = quotas.get(kind)
        usage[kind] = QuotaUsage(used=used, limit=int(limit) if limit is not None else None)
    return UsageOut(
        org_id=org.id,
        period=current_period(),
        plan=plan.name if plan else None,
        usage=usage,
    )
