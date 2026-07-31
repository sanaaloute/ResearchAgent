"""Test bootstrap: path setup, isolated environment, and shared fixtures."""
from __future__ import annotations

import os
import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = API_DIR.parents[1]
REPO_ROOT = API_DIR.parents[2]

for path in (str(API_DIR), str(BACKEND_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

# Provide deterministic, non-secret settings before any app module imports.
# API database is derived from the core POSTGRES_URI.
os.environ.setdefault("POSTGRES_URI", "sqlite+aiosqlite:///./.tmp_test.db")
os.environ.setdefault("REDIS_URL", "redis://localhost:6399/15")  # unreachable -> memory
os.environ.setdefault("MILVUS_URI", "http://localhost:19530")

# Core LLM / embedding settings (used by the API via src.config).
os.environ.setdefault("LLM_BASE_URL", "http://127.0.0.1:9/v1")
os.environ.setdefault("LLM_API_KEY", "test")
os.environ.setdefault("LLM_MODEL", "test-model")
os.environ.setdefault("EMBEDDING_BASE_URL", "http://127.0.0.1:9/v1")
os.environ.setdefault("EMBEDDING_API_KEY", "test")
os.environ.setdefault("EMBEDDING_MODEL", "test-embedding")

os.environ.setdefault("API_JWT_SECRET", "test-only-jwt-secret-not-for-production")
os.environ.setdefault("API_CORS_ORIGINS", '["http://localhost:3000"]')
os.environ.setdefault("API_UPLOAD_DIR", "backend/uploads")
os.environ.setdefault("API_OAUTH_REDIRECT_BASE", "http://localhost:8001/api/v1/auth/oauth")
os.environ.setdefault("API_PADDLE_SUCCESS_URL", "http://localhost:3000/billing?checkout=success")
os.environ.setdefault("API_PADDLE_CANCEL_URL", "http://localhost:3000/billing?checkout=canceled")
os.environ.setdefault("API_PADDLE_PORTAL_RETURN_URL", "http://localhost:3000/billing")

# Platform LLM catalog used by the settings/catalog tests. Covers every tier,
# a professional-only provider (hidden from lower tiers) and catalog-only
# providers without hardcoded base URLs (tokenfree).
os.environ.setdefault(
    "API_LLM_CATALOG_JSON",
    '{"openrouter": {"label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1",'
    ' "api_key": "test-openrouter-key", "models": ['
    ' {"id": "openai/gpt-4o-mini", "label": "GPT-4o mini", "tier": "basic",'
    '  "input_price": 0.15, "output_price": 0.6},'
    ' {"id": "anthropic/claude-sonnet", "label": "Claude Sonnet", "tier": "standard"},'
    ' {"id": "openai/o1", "label": "O1", "tier": "professional"}]},'
    ' "ollama": {"label": "Ollama (local)", "base_url": "http://localhost:11434",'
    ' "api_key": "", "models": ['
    ' {"id": "qwen3:8b", "label": "Qwen3 8B", "tier": "basic"}]},'
    ' "kimi": {"label": "Kimi", "base_url": "https://api.moonshot.cn/v1",'
    ' "api_key": "test-kimi-key", "models": ['
    ' {"id": "kimi-k2", "label": "Kimi K2", "tier": "standard"}]},'
    ' "tokenfree": {"label": "TokenFree", "base_url": "https://tokenfree.example.com/v1",'
    ' "api_key": "test-tokenfree-key", "models": ['
    ' {"id": "tf-large", "label": "TF Large", "tier": "professional"}]}}',
)

import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

from app.db.base import Base  # noqa: E402
from app.db.seed import seed_plans  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.rate_limit import limiter  # noqa: E402

DEFAULT_PASSWORD = "Str0ngPass!"


@pytest_asyncio.fixture
async def db_engine(tmp_path):
    """A fresh sqlite engine per test, with all tables created and plans seeded."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        await seed_plans(session)
        await session.commit()
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(db_engine):
    """Direct ORM session against the test database (for assertions/fixups)."""
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session


@pytest_asyncio.fixture
async def application(db_engine):
    """The ASGI app with the database dependency overridden to the test engine."""
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)

    async def override_get_db():
        async with factory() as session:
            yield session

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db
    limiter.enabled = False  # keep rate limiting out of the functional tests
    yield app
    limiter.enabled = True


@pytest_asyncio.fixture
async def client(application):
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as async_client:
        yield async_client


@pytest.fixture
def user_factory(client):
    """Register users via the API; returns the parsed ``{user, tokens}`` body."""

    async def _make(
        email: str,
        password: str = DEFAULT_PASSWORD,
        full_name: str = "Test User",
        organization_name: str | None = None,
    ) -> dict:
        payload: dict = {"email": email, "password": password, "full_name": full_name}
        if organization_name:
            payload["organization_name"] = organization_name
        resp = await client.post("/api/v1/auth/register", json=payload)
        assert resp.status_code == 201, resp.text
        return resp.json()

    return _make


def bearer(tokens: dict) -> dict[str, str]:
    """Authorization header for a token bundle returned by register/login."""
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def upgrade_to_standard(client: httpx.AsyncClient, tokens: dict) -> None:
    """Move the caller's organization to the Standard plan (seats quota > 1)."""
    plans_resp = await client.get("/api/v1/billing/plans", headers=bearer(tokens))
    assert plans_resp.status_code == 200, plans_resp.text
    standard = next(p for p in plans_resp.json() if p["name"] == "Standard")
    resp = await client.post(
        "/api/v1/billing/subscription", json={"plan_id": standard["id"]}, headers=bearer(tokens)
    )
    assert resp.status_code == 200, resp.text
