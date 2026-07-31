"""Folder domain: user-defined document folders within a workspace."""
from __future__ import annotations

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Folder(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A folder grouping documents; ``parent_id`` NULL means workspace root.

    The ``(workspace_id, parent_id, name)`` unique constraint cannot cover
    root folders on databases that treat NULLs as distinct (postgres and
    sqlite both do), so root-name uniqueness is enforced in application code
    (``app.routers.folders``).
    """

    __tablename__ = "folders"
    __table_args__ = (
        UniqueConstraint("workspace_id", "parent_id", "name"),
    )

    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    parent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("folders.id", ondelete="RESTRICT"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(255))
