"""Schemas for the ``/settings`` domain (platform-managed LLM catalog)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

LLMProvider = Literal[
    "openai",
    "anthropic",
    "gemini",
    "openrouter",
    "deepseek",
    "groq",
    "mistral",
    "ollama",
    "tokenfree",
    "kimi",
]

LLMTier = Literal["basic", "standard", "professional"]


class ProviderModelInfo(BaseModel):
    id: str
    label: str
    tier: LLMTier


class ProviderCatalogEntry(BaseModel):
    id: str
    label: str
    models: list[ProviderModelInfo]


class LLMSettingsOut(BaseModel):
    provider: str | None
    model: str | None


class LLMSettingsUpdate(BaseModel):
    provider: LLMProvider
    model: str = Field(min_length=1, max_length=255)
