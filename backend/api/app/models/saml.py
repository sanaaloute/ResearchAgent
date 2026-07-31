"""Enterprise SSO: per-organization SAML 2.0 service-provider configuration."""
from __future__ import annotations

from sqlalchemy import Boolean, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class SamlConfig(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One SAML identity-provider configuration per organization."""

    __tablename__ = "saml_configs"

    org_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), unique=True
    )
    # Identity provider (IdP) side
    idp_entity_id: Mapped[str] = mapped_column(String(1024))
    idp_sso_url: Mapped[str] = mapped_column(String(2048))
    idp_slo_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    idp_x509_cert: Mapped[str] = mapped_column(Text)
    # Service provider (our) side
    sp_entity_id: Mapped[str] = mapped_column(String(1024))
    sp_acs_url: Mapped[str] = mapped_column(String(2048))
    # Org role granted to users provisioned via SAML (first user becomes admin).
    default_role: Mapped[str] = mapped_column(String(20), default="member")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
