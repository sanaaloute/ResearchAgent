"""Pydantic schemas for workspace chat."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ConversationCreate(BaseModel):
    title: str = Field(default="New conversation", max_length=500)
    # Optional retrieval scope: restrict answers to these documents.
    document_ids: list[str] | None = None


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=8000)
    # Per-message override of the conversation's retrieval scope.
    document_ids: list[str] | None = None


class MessageOut(BaseModel):
    id: str
    conversation_id: str
    role: str
    content: str
    citations: list[dict[str, Any]] = []
    created_at: datetime

    model_config = {"from_attributes": True}


class ConversationOut(BaseModel):
    id: str
    workspace_id: str
    user_id: str
    title: str
    document_ids: list[str] | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ConversationDetailOut(ConversationOut):
    messages: list[MessageOut] = []
