"""Schemas for the ``/api-keys`` domain."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    scopes: list[str] = Field(default_factory=list, max_length=50)


class ApiKeyCreated(BaseModel):
    """Returned exactly once at creation; ``key`` is the only plaintext copy."""

    id: str
    name: str
    prefix: str
    key: str
    scopes: list[str]
    created_at: datetime


class ApiKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    prefix: str
    scopes: list[str]
    last_used_at: datetime | None
    revoked: bool
    created_at: datetime
