"""Schemas for the ``/billing`` domain."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

QUOTA_KEYS = ("documents", "storage_mb", "research_runs_monthly", "tokens_monthly", "seats")


class PlanOut(BaseModel):
    id: str
    name: str
    price_monthly: float  # major currency units (cents / 100)
    quotas: dict[str, int | None]


class SubscriptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    org_id: str
    plan_id: str
    plan_name: str
    status: str
    current_period_start: datetime | None
    current_period_end: datetime | None


class ChangePlanRequest(BaseModel):
    plan_id: str = Field(min_length=1)
    org_id: str | None = None  # defaults to the caller's first organization


class CheckoutRequest(BaseModel):
    plan_id: str = Field(min_length=1)
    org_id: str | None = None  # defaults to the caller's first organization


class CheckoutResponse(BaseModel):
    checkout_url: str


class PortalRequest(BaseModel):
    org_id: str | None = None


class PortalResponse(BaseModel):
    portal_url: str


class QuotaUsage(BaseModel):
    used: int
    limit: int | None  # None means unlimited


class UsageOut(BaseModel):
    org_id: str
    period: str  # YYYY-MM
    plan: str | None
    usage: dict[str, QuotaUsage]
    extra: dict[str, Any] = Field(default_factory=dict)
