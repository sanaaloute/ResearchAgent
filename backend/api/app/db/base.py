"""Declarative base and shared column helpers for all ORM models."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import DateTime, MetaData, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base with a deterministic constraint naming convention."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def utcnow() -> datetime:
    """Timezone-aware UTC timestamp factory."""
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    """Generate a new UUID4 string (portable across sqlite/postgres)."""
    return str(uuid.uuid4())


class TimestampMixin:
    """Adds ``created_at``/``updated_at`` columns to a model."""

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class UUIDPrimaryKeyMixin:
    """Adds a UUID string primary key column named ``id``."""

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)


# Re-export for model modules that need a plain JSON-typed annotation helper.
JSONDict = dict[str, Any]
JSONList = list[Any]
