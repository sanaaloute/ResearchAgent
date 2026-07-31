"""Seed data for the billing plans (Basic / Standard / Professional)."""
from __future__ import annotations

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.billing import Plan

logger = structlog.get_logger(__name__)

# Quota values use None for "unlimited".
PLAN_SEEDS: list[dict] = [
    {
        "name": "Basic",
        "price_monthly_cents": 0,
        "max_llm_tier": "basic",
        "quotas": {
            "documents": 20,
            "storage_mb": 500,
            "research_runs_monthly": 10,
            "tokens_monthly": 500_000,
            "seats": 1,
        },
    },
    {
        "name": "Standard",
        "price_monthly_cents": 4900,
        "max_llm_tier": "standard",
        "quotas": {
            "documents": 500,
            "storage_mb": 20_000,
            "research_runs_monthly": 200,
            "tokens_monthly": 10_000_000,
            "seats": 10,
        },
    },
    {
        "name": "Professional",
        "price_monthly_cents": 19900,
        "max_llm_tier": "professional",
        "quotas": {
            "documents": None,
            "storage_mb": None,
            "research_runs_monthly": None,
            "tokens_monthly": None,
            "seats": None,
        },
    },
]


async def seed_plans(db: AsyncSession) -> list[Plan]:
    """Insert the default plans if missing; idempotent by plan name.

    Plans are seeded with ``paddle_price_id=None`` unless the operator maps
    plan names to Paddle prices via ``API_PADDLE_PLAN_PRICE_IDS_JSON``; when
    the env map changes, existing rows are updated to match. Existing rows
    are likewise realigned to the seeded ``max_llm_tier``.
    """
    from app.config import get_settings

    price_ids = get_settings().paddle_plan_price_ids
    created: list[Plan] = []
    for seed in PLAN_SEEDS:
        existing = await db.scalar(select(Plan).where(Plan.name == seed["name"]))
        if existing is not None:
            env_price = price_ids.get(existing.name)
            if env_price and existing.paddle_price_id != env_price:
                existing.paddle_price_id = env_price
            if existing.max_llm_tier != seed["max_llm_tier"]:
                existing.max_llm_tier = seed["max_llm_tier"]
            continue
        plan = Plan(
            name=seed["name"],
            price_monthly_cents=seed["price_monthly_cents"],
            quotas=seed["quotas"],
            is_active=True,
            paddle_price_id=price_ids.get(seed["name"]),
            max_llm_tier=seed["max_llm_tier"],
        )
        db.add(plan)
        created.append(plan)
    if created:
        await db.flush()
        logger.info("seeded_plans", count=len(created), names=[p.name for p in created])
    return created
