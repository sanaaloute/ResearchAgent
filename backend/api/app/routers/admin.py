"""Superadmin-only routes: user/org administration, audit logs, usage overview."""
from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.usage import current_period
from app.db.session import get_db
from app.deps import get_current_superadmin
from app.models.ops import AuditLog, UsageRecord
from app.models.organization import Membership, Organization
from app.models.user import User
from app.schemas.admin import (
    AdminOrgOut,
    AdminUserUpdate,
    AuditLogOut,
    OrgUsageTotals,
    UsageOverviewOut,
)
from app.schemas.auth import UserOut
from app.schemas.common import Page, PageParams

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["admin"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("/users", response_model=Page[UserOut], summary="List all users")
async def list_users(
    page: PageParams = Depends(),
    email: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_superadmin),
) -> Page[UserOut]:
    stmt = select(User)
    count_stmt = select(func.count()).select_from(User)
    if email:
        stmt = stmt.where(User.email.contains(email.lower()))
        count_stmt = count_stmt.where(User.email.contains(email.lower()))
    total = await db.scalar(count_stmt)
    users = (
        await db.scalars(
            stmt.order_by(User.created_at.desc()).limit(page.limit).offset(page.offset)
        )
    ).all()
    return Page[UserOut](
        items=[UserOut.model_validate(u) for u in users], total=int(total or 0)
    )


@router.patch("/users/{user_id}", response_model=UserOut, summary="Activate/deactivate/promote a user")
async def update_user(
    user_id: str,
    payload: AdminUserUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_superadmin),
) -> User:
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="user not found")
    if target.id == admin.id and payload.is_active is False:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="cannot deactivate your own account",
        )
    changes: dict[str, bool] = {}
    if payload.is_active is not None and payload.is_active != target.is_active:
        target.is_active = payload.is_active
        changes["is_active"] = payload.is_active
    if payload.is_superadmin is not None and payload.is_superadmin != target.is_superadmin:
        target.is_superadmin = payload.is_superadmin
        changes["is_superadmin"] = payload.is_superadmin
    await record_audit(
        db,
        org_id=None,
        user_id=admin.id,
        action="admin.user.update",
        resource_type="user",
        resource_id=target.id,
        extra=changes,
        ip=_client_ip(request),
    )
    await db.commit()
    return target


@router.get("/organizations", response_model=Page[AdminOrgOut], summary="List all organizations")
async def list_organizations(
    page: PageParams = Depends(),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_superadmin),
) -> Page[AdminOrgOut]:
    total = await db.scalar(select(func.count()).select_from(Organization))
    orgs = (
        await db.scalars(
            select(Organization)
            .order_by(Organization.created_at.desc())
            .limit(page.limit)
            .offset(page.offset)
        )
    ).all()
    items: list[AdminOrgOut] = []
    for org in orgs:
        member_count = await db.scalar(
            select(func.count()).select_from(Membership).where(Membership.org_id == org.id)
        )
        items.append(
            AdminOrgOut(
                id=org.id,
                name=org.name,
                slug=org.slug,
                created_at=org.created_at,
                member_count=int(member_count or 0),
            )
        )
    return Page[AdminOrgOut](items=items, total=int(total or 0))


@router.get("/audit-logs", response_model=Page[AuditLogOut], summary="Query audit logs")
async def query_audit_logs(
    page: PageParams = Depends(),
    org_id: str | None = Query(default=None),
    action: str | None = Query(default=None),
    date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_superadmin),
) -> Page[AuditLogOut]:
    stmt = select(AuditLog)
    count_stmt = select(func.count()).select_from(AuditLog)
    if org_id:
        stmt = stmt.where(AuditLog.org_id == org_id)
        count_stmt = count_stmt.where(AuditLog.org_id == org_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
        count_stmt = count_stmt.where(AuditLog.action == action)
    if date:
        stmt = stmt.where(func.date(AuditLog.created_at) == date)
        count_stmt = count_stmt.where(func.date(AuditLog.created_at) == date)
    total = await db.scalar(count_stmt)
    entries = (
        await db.scalars(
            stmt.order_by(AuditLog.created_at.desc()).limit(page.limit).offset(page.offset)
        )
    ).all()
    return Page[AuditLogOut](
        items=[AuditLogOut.model_validate(entry) for entry in entries],
        total=int(total or 0),
    )


@router.get("/usage", response_model=UsageOverviewOut, summary="Platform usage overview")
async def usage_overview(
    period: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_superadmin),
) -> UsageOverviewOut:
    period = period or current_period()
    rows = (
        await db.execute(
            select(
                UsageRecord.org_id,
                UsageRecord.kind,
                func.coalesce(func.sum(UsageRecord.amount), 0),
            )
            .where(UsageRecord.period == period)
            .group_by(UsageRecord.org_id, UsageRecord.kind)
        )
    ).all()
    totals: dict[str, int] = {}
    by_org_map: dict[str, dict[str, int]] = {}
    for org_id, kind, amount in rows:
        totals[kind] = totals.get(kind, 0) + int(amount)
        by_org_map.setdefault(org_id, {})[kind] = int(amount)
    return UsageOverviewOut(
        period=period,
        totals=totals,
        by_org=[OrgUsageTotals(org_id=org_id, usage=usage) for org_id, usage in by_org_map.items()],
    )
