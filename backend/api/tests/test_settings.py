"""Settings tests: plan-gated provider catalog and LLM selection round-trip."""
from __future__ import annotations

from conftest import bearer, upgrade_to_standard


async def _change_plan(client, tokens: dict, plan_name: str) -> None:
    """Move the caller's organization to the named plan."""
    plans_resp = await client.get("/api/v1/billing/plans", headers=bearer(tokens))
    assert plans_resp.status_code == 200, plans_resp.text
    plan = next(p for p in plans_resp.json() if p["name"] == plan_name)
    resp = await client.post(
        "/api/v1/billing/subscription", json={"plan_id": plan["id"]}, headers=bearer(tokens)
    )
    assert resp.status_code == 200, resp.text


def _model_ids(providers: list[dict], provider_id: str) -> list[str]:
    provider = next(p for p in providers if p["id"] == provider_id)
    return [m["id"] for m in provider["models"]]


async def test_provider_catalog_basic_plan(client, user_factory):
    user = await user_factory("set-providers-basic@example.com", organization_name="Basic Org")
    resp = await client.get("/api/v1/settings/providers", headers=bearer(user["tokens"]))
    assert resp.status_code == 200, resp.text
    providers = resp.json()
    assert isinstance(providers, list)  # bare array, not wrapped
    assert {p["id"] for p in providers} == {"openrouter", "ollama"}
    assert _model_ids(providers, "openrouter") == ["openai/gpt-4o-mini"]
    for provider in providers:
        assert set(provider) == {"id", "label", "models"}
        assert "api_key" not in provider and "base_url" not in provider
        for model in provider["models"]:
            assert set(model) == {"id", "label", "tier"}
            assert model["tier"] == "basic"


async def test_provider_catalog_standard_plan(client, user_factory):
    user = await user_factory("set-providers-standard@example.com", organization_name="Standard Org")
    await upgrade_to_standard(client, user["tokens"])
    resp = await client.get("/api/v1/settings/providers", headers=bearer(user["tokens"]))
    assert resp.status_code == 200, resp.text
    providers = resp.json()
    # tokenfree (professional-only) is omitted entirely: zero visible models.
    assert {p["id"] for p in providers} == {"openrouter", "ollama", "kimi"}
    assert _model_ids(providers, "openrouter") == [
        "openai/gpt-4o-mini",
        "anthropic/claude-sonnet",
    ]


async def test_provider_catalog_professional_plan(client, user_factory):
    user = await user_factory("set-providers-prof@example.com", organization_name="Prof Org")
    await _change_plan(client, user["tokens"], "Professional")
    resp = await client.get("/api/v1/settings/providers", headers=bearer(user["tokens"]))
    assert resp.status_code == 200, resp.text
    providers = resp.json()
    assert {p["id"] for p in providers} == {"openrouter", "ollama", "kimi", "tokenfree"}
    assert _model_ids(providers, "openrouter") == [
        "openai/gpt-4o-mini",
        "anthropic/claude-sonnet",
        "openai/o1",
    ]


async def test_llm_settings_round_trip(client, user_factory):
    user = await user_factory("set-llm@example.com", organization_name="Roundtrip Org")
    headers = bearer(user["tokens"])

    empty = await client.get("/api/v1/settings/llm", headers=headers)
    assert empty.status_code == 200
    assert empty.json() == {"provider": None, "model": None}

    put = await client.put(
        "/api/v1/settings/llm",
        json={"provider": "ollama", "model": "qwen3:8b"},
        headers=headers,
    )
    assert put.status_code == 200, put.text
    assert put.json() == {"provider": "ollama", "model": "qwen3:8b"}

    got = await client.get("/api/v1/settings/llm", headers=headers)
    assert got.json() == {"provider": "ollama", "model": "qwen3:8b"}


async def test_put_rejects_model_above_plan_tier(client, user_factory):
    user = await user_factory("set-llm-tier@example.com", organization_name="Tier Org")
    headers = bearer(user["tokens"])
    # kimi is a standard-tier model; the org is on the Basic plan.
    standard = await client.put(
        "/api/v1/settings/llm",
        json={"provider": "kimi", "model": "kimi-k2"},
        headers=headers,
    )
    assert standard.status_code == 403
    # openai/o1 is professional-tier.
    prof = await client.put(
        "/api/v1/settings/llm",
        json={"provider": "openrouter", "model": "openai/o1"},
        headers=headers,
    )
    assert prof.status_code == 403


async def test_put_rejects_provider_not_in_catalog(client, user_factory):
    user = await user_factory("set-llm-unknown@example.com", organization_name="Unknown Org")
    resp = await client.put(
        "/api/v1/settings/llm",
        json={"provider": "openai", "model": "gpt-4o"},
        headers=bearer(user["tokens"]),
    )
    assert resp.status_code == 403  # valid provider id, but not in the platform catalog


async def test_invalid_provider_rejected(client, user_factory):
    user = await user_factory("set-invalid@example.com")
    resp = await client.put(
        "/api/v1/settings/llm",
        json={"provider": "not-a-provider", "model": "x"},
        headers=bearer(user["tokens"]),
    )
    assert resp.status_code == 422
