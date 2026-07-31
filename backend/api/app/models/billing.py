"""Billing domain: subscription plans and organization subscriptions."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

SUBSCRIPTION_STATUSES = ("active", "trialing", "past_due", "canceled")


class Plan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "plans"

    name: Mapped[str] = mapped_column(String(100), unique=True)
    price_monthly_cents: Mapped[int] = mapped_column(Integer, default=0)
    quotas: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Paddle price (pri_...) this plan maps to; None = not purchasable via Paddle.
    paddle_price_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Highest LLM catalog tier this plan may use ("basic" | "standard" | "professional").
    max_llm_tier: Mapped[str] = mapped_column(String(20), default="basic", server_default="basic")

    subscriptions: Mapped[list["Subscription"]] = relationship(back_populates="plan")


class Subscription(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "subscriptions"

    org_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    plan_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("plans.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(30), default="active")
    # Paddle subscription (sub_...) backing this row, when paid via Paddle.
    paddle_subscription_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True
    )
    current_period_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    current_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    plan: Mapped[Plan] = relationship(back_populates="subscriptions")
