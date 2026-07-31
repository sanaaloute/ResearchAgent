"""Settings routes: platform-managed LLM provider catalog and the user's
provider/model selection.

Providers/models are gated by the caller's organization plan tier; platform
credentials are never exposed — responses carry only ids, labels and tiers.
"""
from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.usage import get_org_plan
from app.db.session import get_db
from app.deps import get_current_user
from app.models.billing import Plan
from app.models.organization import Membership
from app.models.user import User
from app.schemas.settings import LLMSettingsOut, LLMSettingsUpdate, ProviderCatalogEntry
from app.services.provider_catalog import catalog_for_plan, validate_choice

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["settings"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def _caller_plan(db: AsyncSession, user: User) -> Plan | None:
    """Plan of the caller's first organization (same lookup as the billing
    router's implicit-org resolution); ``None`` when the user has no org or
    the org has no subscription (unlimited — sees the full catalog)."""
    membership = await db.scalar(
        select(Membership)
        .where(Membership.user_id == user.id)
        .order_by(Membership.created_at)
        .limit(1)
    )
    if membership is None:
        return None
    return await get_org_plan(db, membership.org_id)


@router.get(
    "/providers",
    response_model=list[ProviderCatalogEntry],
    summary="LLM provider catalog visible to the caller's plan",
)
async def list_providers(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[ProviderCatalogEntry]:
    plan = await _caller_plan(db, user)
    return catalog_for_plan(plan)


@router.get("/llm", response_model=LLMSettingsOut, summary="Current LLM settings")
async def get_llm_settings(user: User = Depends(get_current_user)) -> LLMSettingsOut:
    return LLMSettingsOut(provider=user.llm_provider, model=user.llm_model)


@router.put("/llm", response_model=LLMSettingsOut, summary="Update LLM settings")
async def put_llm_settings(
    payload: LLMSettingsUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> LLMSettingsOut:
    plan = await _caller_plan(db, user)
    validate_choice(plan, payload.provider, payload.model)
    user.llm_provider = payload.provider
    user.llm_model = payload.model
    await record_audit(
        db,
        org_id=None,
        user_id=user.id,
        action="settings.llm.update",
        resource_type="user",
        resource_id=user.id,
        extra={"provider": payload.provider, "model": payload.model},
        ip=_client_ip(request),
    )
    await db.commit()
    return LLMSettingsOut(provider=user.llm_provider, model=user.llm_model)
