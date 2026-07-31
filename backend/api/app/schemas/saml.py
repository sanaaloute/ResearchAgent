"""Schemas for enterprise SAML SSO configuration."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class SamlConfigUpsert(BaseModel):
    idp_entity_id: str = Field(min_length=1, max_length=1024)
    idp_sso_url: str = Field(min_length=1, max_length=2048)
    idp_slo_url: str | None = Field(default=None, max_length=2048)
    idp_x509_cert: str = Field(min_length=1)
    # Optional: derived from the request base URL when omitted.
    sp_entity_id: str | None = Field(default=None, max_length=1024)
    sp_acs_url: str | None = Field(default=None, max_length=2048)
    default_role: str = Field(default="member", pattern="^(admin|member|viewer)$")
    is_active: bool = True


class SamlConfigOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    org_id: str
    idp_entity_id: str
    idp_sso_url: str
    idp_slo_url: str | None
    idp_x509_cert: str
    sp_entity_id: str
    sp_acs_url: str
    default_role: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
