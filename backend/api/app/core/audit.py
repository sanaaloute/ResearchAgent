"""Audit trail recording helper."""
from __future__ import annotations

from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ops import AuditLog

logger = structlog.get_logger(__name__)


async def record_audit(
    db: AsyncSession,
    *,
    org_id: str | None,
    user_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    extra: dict[str, Any] | None = None,
    ip: str | None = None,
) -> AuditLog:
    """Append an immutable audit log entry (flushed, not committed)."""
    entry = AuditLog(
        org_id=org_id,
        user_id=user_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        extra=extra or {},
        ip=ip,
    )
    db.add(entry)
    await db.flush()
    logger.info(
        "audit",
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        org_id=org_id,
        user_id=user_id,
    )
    return entry
