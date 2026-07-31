"""Synchronous SQLAlchemy engine for Celery workers.

The API uses an async engine; workers are plain synchronous processes, so we
derive a sync driver URL from the configured async ``database_url``:
``asyncpg`` → ``psycopg``, ``aiosqlite`` → ``sqlite``.
"""
from __future__ import annotations

from functools import lru_cache

import structlog
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

logger = structlog.get_logger(__name__)


def sync_database_url(database_url: str) -> str:
    """Convert an async SQLAlchemy URL into its synchronous counterpart."""
    url = database_url
    replacements = (
        ("postgresql+asyncpg://", "postgresql+psycopg://"),
        ("postgres+asyncpg://", "postgresql+psycopg://"),
        ("sqlite+aiosqlite://", "sqlite://"),
        ("mysql+aiomysql://", "mysql+pymysql://"),
    )
    for async_prefix, sync_prefix in replacements:
        if url.startswith(async_prefix):
            return sync_prefix + url[len(async_prefix):]
    return url  # already synchronous (or an unknown driver: leave untouched)


@lru_cache
def get_sync_engine() -> Engine:
    """Process-wide sync engine built from the configured database URL."""
    url = sync_database_url(get_settings().database_url)
    logger.info("worker_engine_created", url=url.split("@")[-1])
    return create_engine(url, pool_pre_ping=True)


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return sessionmaker(get_sync_engine(), class_=Session, expire_on_commit=False)


def get_sync_session() -> Session:
    """A new synchronous session (caller must close it)."""
    return _session_factory()()
