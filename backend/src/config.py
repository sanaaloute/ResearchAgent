"""Runtime configuration, injected exclusively through environment variables.

No secrets are ever hardcoded.  Copy `.env.example` to `.env` (loaded
automatically by pydantic-settings) or export the variables directly.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def relative_path(path: str | Path, base: Path = PROJECT_ROOT) -> str:
    """Return a /-separated path relative to the project root."""
    try:
        return Path(path).resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return str(Path(path).as_posix())


def apply_langsmith_env(settings: Settings) -> None:
    """Mirror LangSmith settings into the environment variables LangChain reads.

    Tracing is only enabled when an API key is configured and
    ``langsmith_tracing`` is True.  This should be called before building the
    graph so that LangGraph runs and LLM calls are traced.
    """
    if not settings.langsmith_api_key:
        return
    if settings.langsmith_tracing:
        os.environ["LANGCHAIN_TRACING_V2"] = "true"
    os.environ["LANGCHAIN_API_KEY"] = settings.langsmith_api_key
    os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key
    os.environ["LANGCHAIN_PROJECT"] = settings.langsmith_project
    os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
    os.environ["LANGCHAIN_ENDPOINT"] = settings.langsmith_endpoint
    os.environ["LANGSMITH_ENDPOINT"] = settings.langsmith_endpoint

class Settings(BaseSettings):
    """Application settings sourced from environment variables / .env file."""

    # Allow the caller to point at a different env file (e.g. `.env.local`)
    # before this module is imported.
    model_config = SettingsConfigDict(
        env_file=os.environ.get("ENV_FILE", str(PROJECT_ROOT / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- LLM provider (OpenAI-compatible) ----------------------------------
    # These must be supplied by the environment; no provider defaults are
    # hardcoded so that `.env` remains the single source of truth.
    llm_base_url: str = Field(...)
    llm_api_key: str = Field(...)
    llm_model: str = Field(...)
    llm_provider: str = Field(
        default="openai",
        pattern="^(openai|ollama|openrouter|grok|anthropic|gemini|deepseek|groq|mistral|tokenfree|kimi)$",
    )
    llm_temperature: float = 0.0
    llm_timeout_seconds: int = 180
    llm_max_retries: int = 2

    # --- Embeddings ---------------------------------------------------------
    # Must be supplied by the environment; `.env` is the source of truth.
    embedding_base_url: str = Field(...)
    embedding_api_key: str = Field(...)
    embedding_model: str = Field(...)

    # --- Checkpointer -------------------------------------------------------
    checkpointer_backend: str = Field(default="postgres", pattern="^(postgres|sqlite)$")
    # Required because postgres is the default backend; `.env` provides it.
    postgres_uri: str = Field(...)
    sqlite_path: str = ".data/checkpoints.sqlite3"

    # --- Vector store -------------------------------------------------------
    # Milvus is the only supported vector database; the field is kept so
    # existing .env files with VECTOR_STORE_BACKEND=milvus keep working.
    vector_store_backend: str = Field(default="milvus", pattern="^milvus$")
    milvus_uri: str = Field(...)

    # --- Reranker -----------------------------------------------------------
    reranker_backend: str = Field(default="none", pattern="^(cross_encoder|none)$")
    reranker_model: str = "BAAI/bge-reranker-v2-m3"

    # --- Retrieval tuning ---------------------------------------------------
    retrieval_top_k: int = 8
    rerank_top_k: int = 5
    rrf_k: int = 60
    chunk_max_chars: int = 1400

    # --- Internet research (search + crawl, disabled by default) ------------
    # Provider selection: Tavily when tavily_api_key is set, else SearXNG when
    # searxng_base_url is set, else no internet research.
    internet_search_enabled: bool = False
    tavily_api_key: str | None = None
    searxng_base_url: str | None = None
    internet_max_results: int = 5
    internet_crawl_pages: int = 3
    internet_timeout_seconds: int = 20

    # --- Planner ------------------------------------------------------------
    min_subtasks: int = 2
    max_subtasks: int = 6

    # --- Output -------------------------------------------------------------
    output_dir: str = "backend/outputs"

    # --- Demo hook: reproducibly fail reading one source_id -----------------
    simulate_source_failure: str = ""

    # --- Optional Redis report cache ----------------------------------------
    redis_url: str = ""
    redis_cache_ttl_seconds: int = 3600

    # --- Optional LangSmith monitoring --------------------------------------
    langsmith_api_key: str = ""
    langsmith_project: str = "research-agent"
    langsmith_endpoint: str = "https://api.smith.langchain.com"
    langsmith_tracing: bool = True

    def abs_sqlite_path(self) -> Path:
        p = Path(self.sqlite_path)
        return p if p.is_absolute() else PROJECT_ROOT / p

    def abs_output_dir(self) -> Path:
        p = Path(self.output_dir)
        return p if p.is_absolute() else PROJECT_ROOT / p


@lru_cache
def get_settings() -> Settings:
    return Settings()
