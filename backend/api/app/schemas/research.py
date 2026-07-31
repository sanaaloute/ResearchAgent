"""Pydantic schemas for research runs."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class ResearchCreate(BaseModel):
    question: str = Field(min_length=3, max_length=4000)
    use_internet: bool = False
    # Both omitted = whole workspace. An explicit (even empty) selection
    # scopes the run; folder ids expand to all descendant folders' documents.
    document_ids: list[str] | None = None
    folder_ids: list[str] | None = None


class ResearchResume(BaseModel):
    action: Literal["approve", "reject"]
    feedback: str = Field(default="", max_length=4000)


class ResearchRunOut(BaseModel):
    id: str
    workspace_id: str
    user_id: str
    question: str
    use_internet: bool
    status: str
    thread_id: str
    report_markdown: str | None = None
    claims: list[dict[str, Any]] = []
    limitations: list[str] = []
    token_usage: dict[str, Any] = {}
    document_selection: dict[str, Any] | None = None
    error: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ResearchTraceOut(BaseModel):
    run_id: str
    status: str
    trace: dict[str, Any]
