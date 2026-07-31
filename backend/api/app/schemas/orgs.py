"""Schemas for the ``/orgs`` domain: organizations, members, teams, invites."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

OrgRole = Literal["owner", "admin", "member", "viewer"]


class OrgCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    slug: str | None = Field(default=None, min_length=1, max_length=255, pattern=r"^[a-z0-9-]+$")


class OrgUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)


class OrgOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    slug: str
    created_at: datetime
    role: OrgRole | None = None  # populated on the "my orgs" listing


class MemberOut(BaseModel):
    user_id: str
    email: EmailStr
    full_name: str
    role: OrgRole
    created_at: datetime


class MemberAddRequest(BaseModel):
    user_email: EmailStr
    role: OrgRole = "member"


class MemberRoleUpdate(BaseModel):
    role: OrgRole


class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class TeamUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)


class TeamOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    org_id: str
    name: str
    created_at: datetime
    member_count: int = 0


class TeamMemberAdd(BaseModel):
    user_id: str = Field(min_length=1)


class TeamMemberOut(BaseModel):
    user_id: str
    email: EmailStr
    full_name: str


class InvitationCreate(BaseModel):
    email: EmailStr
    role: OrgRole = "member"


class InvitationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    org_id: str
    email: EmailStr
    role: OrgRole
    invite_token: str  # returned once; delivery (email) is out of scope
    expires_at: datetime
    accepted: bool
    created_at: datetime
