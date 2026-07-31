"""Runtime configuration for the API service, injected via environment variables.

API-specific settings use the ``API_`` prefix. Infrastructure settings that are
shared with the research core (database, Redis, embeddings, Milvus) are read from
the core config so the root ``.env`` file has a single source of truth for each
value.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
import re

import structlog
from pydantic import BaseModel, Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.config import get_settings as get_core_settings

# Repository root: backend/api/app/config.py -> backend/api -> backend -> <root>
PROJECT_ROOT = Path(__file__).resolve().parents[3]

logger = structlog.get_logger(__name__)


# Legacy tier names accepted in ``API_LLM_CATALOG_JSON`` for backward
# compatibility with pre-rename deployments; normalized at parse time.
LEGACY_TIER_ALIASES = {"free": "basic", "pro": "standard", "enterprise": "professional"}


class CatalogModel(BaseModel):
    """One model offered by a platform-managed provider."""

    id: str
    label: str = ""
    tier: Literal["basic", "standard", "professional"] = "basic"
    # Optional USD-per-1M-token prices fed into the cost-estimation table.
    input_price: float | None = None
    output_price: float | None = None

    @field_validator("tier", mode="before")
    @classmethod
    def _normalize_legacy_tier(cls, value: object) -> object:
        """Map legacy tier names (free/pro/enterprise) to their new names."""
        if isinstance(value, str):
            return LEGACY_TIER_ALIASES.get(value, value)
        return value


class CatalogProvider(BaseModel):
    """A platform-managed provider entry from ``API_LLM_CATALOG_JSON``."""

    label: str = ""
    base_url: str | None = None
    api_key: str = ""
    models: list[CatalogModel] = Field(default_factory=list)


class Settings(BaseSettings):
    """API service settings (env prefix ``API_``).

    Infrastructure that is shared with the research core is not duplicated here;
    use the provided properties to read ``database_url``, ``redis_url``,
    ``embedding_*`` and ``milvus_uri`` from the core config.
    """

    model_config = SettingsConfigDict(
        env_prefix="API_",
        env_file=(PROJECT_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # JWT — must be supplied by the environment; no hardcoded secrets.
    jwt_secret: str = Field(...)
    jwt_access_ttl_seconds: int = 900
    jwt_refresh_ttl_seconds: int = 2_592_000  # 30 days

    # Field-level encryption (Fernet) — deprecated: no longer used now that
    # user LLM keys are gone. Kept optional so existing env files still parse.
    secret_encryption_key: str = ""

    # HTTP
    cors_origins: list[str] = Field(...)
    rate_limit_per_minute: int = 120

    # Uploads
    upload_dir: str = Field(...)
    max_upload_mb: int = 50

    # OAuth providers (empty = disabled)
    oauth_google_client_id: str = ""
    oauth_google_client_secret: str = ""
    oauth_github_client_id: str = ""
    oauth_github_client_secret: str = ""
    oauth_redirect_base: str = Field(...)

    # Paddle billing (empty API key = Paddle disabled, internal plan flow only)
    paddle_api_key: str = ""
    # "sandbox" -> https://sandbox-api.paddle.com, "live" -> https://api.paddle.com
    paddle_environment: Literal["sandbox", "live"] = "sandbox"
    paddle_webhook_secret: str = ""
    paddle_success_url: str = Field(...)
    paddle_cancel_url: str = Field(...)
    paddle_portal_return_url: str = Field(...)
    # Optional plan name -> Paddle price id map applied when seeding plans,
    # e.g. {"Standard": "pri_123", "Professional": "pri_456"}
    paddle_plan_price_ids_json: str = ""

    # Celery (defaults to Redis)
    celery_broker_url: str = ""
    celery_result_backend: str = ""

    # Object storage for document originals / parsed text
    storage_backend: Literal["local", "s3"] = "local"
    # S3-compatible object storage (used when storage_backend="s3";
    # MinIO in dev, any S3 in prod)
    s3_endpoint_url: str = "http://localhost:9000"
    s3_bucket: str = "deepresearch"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_region: str = "us-east-1"
    s3_path_prefix: str = ""

    # Local hybrid-index persistence (BM25 sidecar + index artifacts;
    # vectors live in Milvus)
    index_dir: str = ".data/ws_indexes"

    # ClamAV virus scanning (empty host disables scanning — no-op hook)
    clamav_host: str = ""
    clamav_port: int = 3310

    # Logging
    log_level: str = "INFO"

    # Chat
    chat_context_messages: int = 10

    # Token pricing in USD per 1M tokens, as JSON overriding/extending the
    # built-in defaults, e.g. {"gpt-4o-mini": {"input": 0.15, "output": 0.60}}
    model_prices_json: str = ""

    # Platform-managed LLM catalog, gated per plan tier. JSON object keyed by
    # provider id, e.g. {"openrouter": {"base_url": ..., "api_key": ...,
    # "models": [{"id": ..., "label": ..., "tier": "basic"}]}}. Legacy tier
    # names ("free"/"pro"/"enterprise") are accepted and normalized to
    # "basic"/"standard"/"professional". Providers whose JSON fails validation
    # are skipped with a warning, never crashing startup.
    llm_catalog_json: str = "{}"

    @property
    def database_url(self) -> str:
        """Async SQLAlchemy URL derived from the core ``POSTGRES_URI``.

        If the core URI already starts with ``postgresql+asyncpg://`` or is not a
        Postgres URI (e.g. sqlite for tests), it is returned as-is. Otherwise
        ``postgresql://`` is replaced with ``postgresql+asyncpg://`` and the
        libpq-style ``sslmode`` query parameter is renamed to asyncpg's ``ssl``
        (asyncpg rejects ``sslmode``; both accept the same mode values).
        """
        uri = get_core_settings().postgres_uri
        if uri.startswith("postgresql://"):
            uri = uri.replace("postgresql://", "postgresql+asyncpg://", 1)
        if uri.startswith("postgresql+asyncpg://"):
            uri = re.sub(r"([?&])sslmode=", r"\1ssl=", uri)
        return uri

    @property
    def redis_url(self) -> str:
        """Redis URL shared with the research core."""
        return get_core_settings().redis_url

    @property
    def milvus_uri(self) -> str:
        """Milvus URI shared with the research core."""
        return get_core_settings().milvus_uri

    @property
    def embedding_base_url(self) -> str:
        """Embedding endpoint base URL shared with the research core."""
        return get_core_settings().embedding_base_url

    @property
    def embedding_api_key(self) -> str:
        """Embedding endpoint API key shared with the research core."""
        return get_core_settings().embedding_api_key

    @property
    def embedding_model(self) -> str:
        """Embedding model name shared with the research core."""
        return get_core_settings().embedding_model

    @property
    def llm_catalog(self) -> dict[str, CatalogProvider]:
        """Platform LLM catalog parsed from ``llm_catalog_json``.

        Invalid top-level JSON yields an empty catalog; a provider entry that
        fails validation is skipped with a warning (startup never crashes).
        """
        if not self.llm_catalog_json:
            return {}
        import json

        try:
            raw = json.loads(self.llm_catalog_json)
        except (ValueError, TypeError):
            logger.warning("llm_catalog_invalid_json")
            return {}
        if not isinstance(raw, dict):
            logger.warning("llm_catalog_invalid_json")
            return {}
        catalog: dict[str, CatalogProvider] = {}
        for name, entry in raw.items():
            try:
                catalog[str(name)] = CatalogProvider.model_validate(entry)
            except ValidationError:
                logger.warning("llm_catalog_invalid_provider", provider=name)
        return catalog

    @property
    def model_prices(self) -> dict[str, dict[str, float]]:
        """Merged per-model price table (USD per 1M input/output tokens).

        Precedence (lowest to highest): built-in defaults, per-model prices
        from the LLM catalog, then the ``model_prices_json`` override.
        """
        defaults: dict[str, dict[str, float]] = {
            "gpt-4o-mini": {"input": 0.15, "output": 0.60},
            "gpt-4o": {"input": 2.50, "output": 10.00},
            "claude-3-5-sonnet-latest": {"input": 3.00, "output": 15.00},
            "claude-3-5-haiku-latest": {"input": 0.80, "output": 4.00},
            "gemini-1.5-flash": {"input": 0.075, "output": 0.30},
            "gemini-1.5-pro": {"input": 1.25, "output": 5.00},
            "deepseek-chat": {"input": 0.27, "output": 1.10},
            "mistral-large-latest": {"input": 2.00, "output": 6.00},
            "llama-3.3-70b-versatile": {"input": 0.59, "output": 0.79},
        }
        for provider in self.llm_catalog.values():
            for model in provider.models:
                if model.input_price is None and model.output_price is None:
                    continue
                defaults[model.id] = {
                    "input": float(model.input_price or 0.0),
                    "output": float(model.output_price or 0.0),
                }
        if self.model_prices_json:
            import json

            try:
                overrides = json.loads(self.model_prices_json)
                for model, prices in overrides.items():
                    defaults[model] = {
                        "input": float(prices.get("input", 0.0)),
                        "output": float(prices.get("output", 0.0)),
                    }
            except (ValueError, TypeError, AttributeError):
                pass  # invalid JSON: keep defaults
        return defaults

    def estimate_cost_usd(self, model: str, input_tokens: int, output_tokens: int) -> float:
        """Estimated USD cost for a call; 0.0 for unknown models."""
        prices = self.model_prices.get(model)
        if not prices:
            return 0.0
        return (input_tokens * prices["input"] + output_tokens * prices["output"]) / 1_000_000

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_cors_origins(cls, value: object) -> object:
        """Accept comma-separated strings in addition to JSON lists."""
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @property
    def paddle_configured(self) -> bool:
        """True when a Paddle API key is set (checkout/portal available)."""
        return bool(self.paddle_api_key)

    @property
    def paddle_webhook_configured(self) -> bool:
        """True when webhook signature verification can run."""
        return bool(self.paddle_api_key and self.paddle_webhook_secret)

    @property
    def paddle_plan_price_ids(self) -> dict[str, str]:
        """Plan name -> Paddle price id map from ``paddle_plan_price_ids_json``."""
        if not self.paddle_plan_price_ids_json:
            return {}
        import json

        try:
            raw = json.loads(self.paddle_plan_price_ids_json)
        except (ValueError, TypeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {str(name): str(price) for name, price in raw.items()}

    @property
    def broker_url(self) -> str:
        """Celery broker URL, defaulting to ``redis_url``."""
        return self.celery_broker_url or self.redis_url

    @property
    def result_backend(self) -> str:
        """Celery result backend, defaulting to ``redis_url``."""
        return self.celery_result_backend or self.redis_url


@lru_cache
def get_settings() -> Settings:
    """Return the cached process-wide settings instance."""
    return Settings()
