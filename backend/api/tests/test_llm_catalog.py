"""Unit tests for the plan-gated provider catalog, credential resolution,
``build_core_settings`` and the accompanying alembic migration.

These run against the test catalog configured in ``conftest.py``
(``API_LLM_CATALOG_JSON``): openrouter (basic/standard/professional models),
ollama (basic), kimi (standard) and tokenfree (professional only).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.config import Settings, get_settings
from app.models.billing import Plan
from app.models.user import User
from app.services.llm_factory import build_core_settings
from app.services.provider_catalog import (
    TIER_RANK,
    catalog_for_plan,
    resolve_credentials,
    validate_choice,
)


def _plan(tier: str) -> Plan:
    return Plan(name=tier.title(), max_llm_tier=tier)


def _ids(entries) -> set[str]:
    return {entry.id for entry in entries}


# --- catalog_for_plan --------------------------------------------------------


def test_basic_plan_sees_only_basic_models() -> None:
    entries = catalog_for_plan(_plan("basic"))
    assert _ids(entries) == {"openrouter", "ollama"}
    for entry in entries:
        assert all(model.tier == "basic" for model in entry.models)


def test_standard_plan_sees_basic_and_standard_models() -> None:
    entries = catalog_for_plan(_plan("standard"))
    assert _ids(entries) == {"openrouter", "ollama", "kimi"}
    openrouter = next(e for e in entries if e.id == "openrouter")
    assert [m.id for m in openrouter.models] == ["openai/gpt-4o-mini", "anthropic/claude-sonnet"]


def test_professional_plan_sees_everything() -> None:
    entries = catalog_for_plan(_plan("professional"))
    assert _ids(entries) == {"openrouter", "ollama", "kimi", "tokenfree"}


def test_provider_with_zero_visible_models_is_omitted() -> None:
    # tokenfree only has a professional-tier model.
    assert "tokenfree" not in _ids(catalog_for_plan(_plan("basic")))
    assert "tokenfree" not in _ids(catalog_for_plan(_plan("standard")))


def test_org_without_plan_sees_everything() -> None:
    entries = catalog_for_plan(None)
    assert _ids(entries) == {"openrouter", "ollama", "kimi", "tokenfree"}


def test_catalog_never_exposes_credentials() -> None:
    entries = catalog_for_plan(None)
    for entry in entries:
        assert not hasattr(entry, "api_key")
        assert not hasattr(entry, "base_url")


# --- validate_choice ---------------------------------------------------------


def test_validate_choice_allows_visible_model() -> None:
    validate_choice(_plan("basic"), "ollama", "qwen3:8b")  # no raise
    validate_choice(_plan("standard"), "kimi", "kimi-k2")


def test_validate_choice_rejects_above_tier() -> None:
    with pytest.raises(HTTPException) as excinfo:
        validate_choice(_plan("basic"), "kimi", "kimi-k2")
    assert excinfo.value.status_code == 403


def test_validate_choice_rejects_unknown_provider_or_model() -> None:
    with pytest.raises(HTTPException):
        validate_choice(None, "openai", "gpt-4o")  # provider not in catalog
    with pytest.raises(HTTPException):
        validate_choice(None, "ollama", "no-such-model")


# --- resolve_credentials -----------------------------------------------------


def test_resolve_credentials_from_catalog() -> None:
    assert resolve_credentials("kimi") == ("https://api.moonshot.cn/v1", "test-kimi-key")
    assert resolve_credentials("tokenfree") == (
        "https://tokenfree.example.com/v1",
        "test-tokenfree-key",
    )


def test_resolve_credentials_falls_back_to_default_base_url() -> None:
    # "openai" is not in the test catalog but has a hardcoded default endpoint.
    assert resolve_credentials("openai") == ("https://api.openai.com/v1", None)


def test_resolve_credentials_unknown_provider() -> None:
    assert resolve_credentials("does-not-exist") == (None, None)


# --- build_core_settings -----------------------------------------------------


def test_build_core_settings_resolves_platform_credentials() -> None:
    user = User(email="catalog-user@example.com", llm_provider="kimi", llm_model="kimi-k2")
    settings = build_core_settings(user)
    assert settings.llm_provider == "kimi"
    assert settings.llm_base_url == "https://api.moonshot.cn/v1"
    assert settings.llm_api_key == "test-kimi-key"
    assert settings.llm_model == "kimi-k2"


def test_build_core_settings_unknown_provider_falls_back_to_platform() -> None:
    user = User(email="nobody@example.com", llm_provider="does-not-exist", llm_model="x")
    settings = build_core_settings(user)
    platform = build_core_settings(None)
    assert settings.llm_provider == platform.llm_provider
    assert settings.llm_base_url == platform.llm_base_url
    assert settings.llm_model == platform.llm_model


# --- catalog config parsing / prices -----------------------------------------


def test_invalid_catalog_json_never_crashes() -> None:
    settings = Settings(llm_catalog_json="{not valid json")
    assert settings.llm_catalog == {}


def test_invalid_provider_entry_is_skipped() -> None:
    settings = Settings(
        llm_catalog_json=(
            '{"good": {"models": [{"id": "m1"}]},'
            ' "bad": {"models": [{"id": "m2", "tier": "platinum"}]}}'
        )
    )
    assert set(settings.llm_catalog) == {"good"}
    assert settings.llm_catalog["good"].models[0].tier == "basic"  # default tier


def test_legacy_tier_names_are_normalized() -> None:
    """Old configs using free/pro/enterprise still parse, mapped to new names."""
    settings = Settings(
        llm_catalog_json=(
            '{"p": {"models": [{"id": "m1", "tier": "free"},'
            ' {"id": "m2", "tier": "pro"}, {"id": "m3", "tier": "enterprise"}]}}'
        )
    )
    assert [m.tier for m in settings.llm_catalog["p"].models] == [
        "basic",
        "standard",
        "professional",
    ]


def test_catalog_prices_feed_cost_estimation() -> None:
    # openai/gpt-4o-mini carries catalog prices (0.15/0.6 USD per 1M tokens).
    assert get_settings().estimate_cost_usd("openai/gpt-4o-mini", 1_000_000, 1_000_000) == 0.75


def test_tier_rank_orders_tiers() -> None:
    assert TIER_RANK == {"basic": 0, "standard": 1, "professional": 2}


# --- migration ---------------------------------------------------------------


def test_migration_module_imports() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "20260730_1505_llm_catalog_plan_tiers.py"
    )
    spec = importlib.util.spec_from_file_location("migration_llm_catalog_plan_tiers", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "b4d21e7c9a05"
    assert module.down_revision == "8f3a1c2b9d04"
    assert callable(module.upgrade)
    assert callable(module.downgrade)
