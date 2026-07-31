"""Schemas for the documents API."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class DocumentOut(BaseModel):
    """Public document representation (matches the API contract)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    folder_id: str | None = None
    filename: str
    content_type: str
    size_bytes: int
    status: str
    error: str | None = None
    page_count: int | None = None
    chunk_count: int
    created_at: datetime


class DocumentListOut(BaseModel):
    """Paginated document list."""

    items: list[DocumentOut]
    total: int


class DocumentsMove(BaseModel):
    """Move documents into a folder (``folder_id: null`` moves to the root)."""

    document_ids: list[str] = Field(min_length=1)
    folder_id: str | None = None


class DocumentsMoveOut(BaseModel):
    moved: int


class ChunkOut(BaseModel):
    """One chunk of a parsed document."""

    model_config = ConfigDict(from_attributes=True)

    chunk_uid: str
    chunk_index: int
    heading_path: str | None = None
    text: str
    start_offset: int
    end_offset: int


class DocumentPreviewOut(BaseModel):
    """Parsed markdown plus the chunk list for a document."""

    document: DocumentOut
    parsed_markdown: str | None = None
    chunks: list[ChunkOut]
