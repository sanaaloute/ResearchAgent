"""Async database engine, session factory, and FastAPI dependency."""
from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import get_settings


def build_engine(database_url: str | None = None) -> AsyncEngine:
    """Create an async engine for the given (or configured) database URL."""
    url = database_url or get_settings().database_url
    return create_async_engine(url, pool_pre_ping=True)


engine: AsyncEngine = build_engine()

async_session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
    engine, class_=AsyncSession, expire_on_commit=False
)


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a request-scoped async session."""
    async with async_session_factory() as session:
        yield session
