"""Access to per-run dependencies (settings, LLM client) from LangGraph config."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langchain_core.runnables import RunnableConfig

from ..config import Settings, get_settings
from ..llm import LLMClient


def get_settings_from(config: RunnableConfig) -> Settings:
    return config.get("configurable", {}).get("settings") or get_settings()


def get_llm(config: RunnableConfig) -> LLMClient:
    client = config.get("configurable", {}).get("llm")
    if client is not None:
        return client
    return LLMClient(get_settings_from(config))


def get_snapshot_store(config: RunnableConfig) -> Any | None:
    """Optional cross-worker index snapshot store (None for CLI runs)."""
    return config.get("configurable", {}).get("snapshot_store")


def get_event_sink(config: RunnableConfig) -> Callable[[dict], None] | None:
    """Optional run-event callback (node lifecycle + report_token events)."""
    return config.get("configurable", {}).get("on_event")
