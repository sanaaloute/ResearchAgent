"""Per-user LLM resolution: build a research-core LLMClient from the user's
provider/model selection against the platform-managed catalog.

Users only select a provider and a model; credentials (base URL, API key)
are platform-managed via the catalog (``app.services.provider_catalog``).
Everything else (embeddings, retrieval, temperatures) is platform-managed.
"""
from __future__ import annotations

import structlog

from app.models.user import User
from app.services.provider_catalog import resolve_credentials
from src.config import Settings as CoreSettings
from src.config import get_settings as get_core_settings
from src.llm import LLMClient

logger = structlog.get_logger(__name__)

# Default OpenAI-compatible endpoints per provider ("ollama" uses its native
# API). Used as the base URL when the catalog entry does not specify one;
# providers without a default here (e.g. "tokenfree") must be configured in
# the platform catalog.
PROVIDER_BASE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "openrouter": "https://openrouter.ai/api/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "ollama": "http://localhost:11434",
    "grok": "https://api.x.ai/v1",
    "kimi": "https://api.moonshot.cn/v1",
}

SUPPORTED_PROVIDERS: tuple[str, ...] = tuple(PROVIDER_BASE_URLS)


def build_core_settings(user: User | None) -> CoreSettings:
    """Core settings for a run: platform defaults overlaid with the user's
    provider/model selection resolved against the platform catalog."""
    base = get_core_settings()
    if user is None or not user.llm_provider:
        return base
    provider = user.llm_provider
    base_url, api_key = resolve_credentials(provider)
    if base_url is None:
        logger.warning("llm_factory_unknown_provider", provider=provider)
        return base
    update: dict[str, object] = {
        "llm_provider": provider,
        "llm_base_url": base_url,
    }
    if user.llm_model:
        update["llm_model"] = user.llm_model
    if api_key:
        update["llm_api_key"] = api_key
    return base.model_copy(update=update)


def build_llm_for_user(user: User | None) -> tuple[CoreSettings, LLMClient]:
    """Return ``(core_settings, llm_client)`` for the given user (or platform)."""
    settings = build_core_settings(user)
    return settings, LLMClient(settings)


def token_usage_of(llm: LLMClient) -> dict[str, object]:
    """Token usage accumulated on a client plus the estimated USD cost."""
    from app.config import get_settings

    input_tokens = llm.total_input_tokens
    output_tokens = llm.total_output_tokens
    return {
        "model": llm.model_name,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "estimated_cost_usd": round(
            get_settings().estimate_cost_usd(llm.model_name, input_tokens, output_tokens),
            6,
        ),
    }
