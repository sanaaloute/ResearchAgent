"""Shared schema primitives: pagination envelope and query parameters."""
from __future__ import annotations

from typing import Generic, TypeVar

from fastapi import Query
from pydantic import BaseModel, Field

ItemT = TypeVar("ItemT")


class Page(BaseModel, Generic[ItemT]):
    """Generic paginated list envelope: ``{items: [...], total: n}``."""

    items: list[ItemT]
    total: int


class PageParams:
    """Reusable ``?limit=&offset=`` query-parameter dependency."""

    def __init__(
        self,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> None:
        self.limit = limit
        self.offset = offset


class IdOut(BaseModel):
    """Minimal acknowledgement carrying a single resource id."""

    id: str = Field(min_length=1)
