"""Pydantic schemas for document capabilities."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class SummarizeRequest(BaseModel):
    style: Literal["brief", "detailed"] = "brief"


class CompareRequest(BaseModel):
    document_ids: list[str] = Field(min_length=2, max_length=10)
    aspects: list[str] | None = Field(default=None, max_length=10)


class TranslateRequest(BaseModel):
    target_language: str = Field(min_length=2, max_length=60)


class ConvertRequest(BaseModel):
    target_format: Literal["markdown", "html", "docx", "pdf"]


class CapabilityResultOut(BaseModel):
    output: dict[str, Any]
    citations: list[dict[str, Any]] = []
    token_usage: dict[str, Any] = {}


class ConvertResultOut(BaseModel):
    download_url: str
    target_format: str
