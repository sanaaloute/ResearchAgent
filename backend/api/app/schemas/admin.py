"""Schemas for the superadmin-only ``/admin`` domain."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class AdminUserUpdate(BaseModel):
    is_active: bool | None = None
    is_superadmin: bool | None = None


class AdminOrgOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    slug: str
    created_at: datetime
    member_count: int = 0


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    org_id: str | None
    user_id: str | None
    action: str
    resource_type: str
    resource_id: str | None
    extra: dict[str, Any]
    ip: str | None
    created_at: datetime


class OrgUsageTotals(BaseModel):
    org_id: str
    usage: dict[str, int]


class UsageOverviewOut(BaseModel):
    period: str  # YYYY-MM
    totals: dict[str, int]
    by_org: list[OrgUsageTotals]
