"""Plan-gated view over the platform-managed LLM catalog.

Providers and models come from ``API_LLM_CATALOG_JSON`` (see
``app.config.Settings.llm_catalog``); each model carries a tier and callers
only see models at or below their organization plan's ``max_llm_tier``.
Platform credentials (base URL / API key) are resolved here too — they are
never exposed through the API.
"""
from __future__ import annotations

import structlog
from fastapi import HTTPException, status

from app.config import get_settings
from app.models.billing import Plan
from app.schemas.settings import ProviderCatalogEntry, ProviderModelInfo

logger = structlog.get_logger(__name__)

TIER_RANK = {"basic": 0, "standard": 1, "professional": 2}


def _max_rank(plan: Plan | None) -> int:
    """Highest visible tier rank; organizations with no plan see everything."""
    if plan is None:
        return max(TIER_RANK.values())
    return TIER_RANK.get(plan.max_llm_tier, TIER_RANK["basic"])


def catalog_for_plan(plan: Plan | None) -> list[ProviderCatalogEntry]:
    """Catalog entries visible to ``plan``; providers with zero visible
    models are omitted. Never exposes credentials."""
    max_rank = _max_rank(plan)
    entries: list[ProviderCatalogEntry] = []
    for provider_id, provider in get_settings().llm_catalog.items():
        models = [
            ProviderModelInfo(id=model.id, label=model.label or model.id, tier=model.tier)
            for model in provider.models
            if TIER_RANK[model.tier] <= max_rank
        ]
        if not models:
            continue
        entries.append(
            ProviderCatalogEntry(
                id=provider_id,
                label=provider.label or provider_id,
                models=models,
            )
        )
    return entries


def validate_choice(plan: Plan | None, provider: str, model: str) -> None:
    """Raise 403 unless ``provider``/``model`` is visible in the plan's catalog."""
    for entry in catalog_for_plan(plan):
        if entry.id == provider and any(m.id == model for m in entry.models):
            return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=f"model {provider}/{model} is not available on your plan",
    )


def resolve_credentials(provider: str) -> tuple[str | None, str | None]:
    """Platform ``(base_url, api_key)`` for ``provider``.

    The base URL falls back to the hardcoded provider defaults when the
    catalog entry does not specify one; either side is ``None`` when the
    provider is not configured at all.
    """
    from app.services.llm_factory import PROVIDER_BASE_URLS

    entry = get_settings().llm_catalog.get(provider)
    base_url = (entry.base_url if entry and entry.base_url else None) or PROVIDER_BASE_URLS.get(
        provider
    )
    api_key = entry.api_key if entry and entry.api_key else None
    return base_url, api_key
