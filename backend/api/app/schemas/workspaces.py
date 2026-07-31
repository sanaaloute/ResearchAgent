"""Schemas for the ``/workspaces`` domain."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

WorkspaceRole = Literal["owner", "editor", "viewer"]


class WorkspaceCreate(BaseModel):
    org_id: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    org_id: str
    name: str
    description: str
    created_at: datetime


class WorkspaceMemberAdd(BaseModel):
    user_id: str = Field(min_length=1)
    role: WorkspaceRole = "editor"


class WorkspaceMemberUpdate(BaseModel):
    role: WorkspaceRole


class WorkspaceMemberOut(BaseModel):
    user_id: str
    email: EmailStr
    full_name: str
    role: WorkspaceRole
    created_at: datetime
