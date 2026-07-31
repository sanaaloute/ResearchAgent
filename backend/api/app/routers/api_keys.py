"""API key routes: issue (plaintext shown once), list (prefix only), revoke."""
from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.db.session import get_db
from app.deps import get_current_user
from app.models.credentials import ApiKey
from app.models.user import User
from app.schemas.api_keys import ApiKeyCreate, ApiKeyCreated, ApiKeyOut
from app.schemas.common import Page, PageParams
from app.security import api_keys as api_key_security

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["api-keys"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post(
    "",
    response_model=ApiKeyCreated,
    status_code=status.HTTP_201_CREATED,
    summary="Create an API key (plaintext returned once)",
)
async def create_api_key(
    payload: ApiKeyCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ApiKeyCreated:
    key, prefix, hashed = api_key_security.generate_api_key()
    record = ApiKey(
        user_id=user.id,
        name=payload.name,
        prefix=prefix,
        hashed_key=hashed,
        scopes=payload.scopes,
    )
    db.add(record)
    await db.flush()
    await record_audit(
        db,
        org_id=None,
        user_id=user.id,
        action="api_key.create",
        resource_type="api_key",
        resource_id=record.id,
        extra={"name": payload.name, "prefix": prefix},
        ip=_client_ip(request),
    )
    await db.commit()
    return ApiKeyCreated(
        id=record.id,
        name=record.name,
        prefix=prefix,
        key=key,
        scopes=record.scopes,
        created_at=record.created_at,
    )


@router.get("", response_model=Page[ApiKeyOut], summary="List my API keys (prefixes only)")
async def list_api_keys(
    page: PageParams = Depends(),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Page[ApiKeyOut]:
    total = await db.scalar(
        select(func.count()).select_from(ApiKey).where(ApiKey.user_id == user.id)
    )
    records = (
        await db.scalars(
            select(ApiKey)
            .where(ApiKey.user_id == user.id)
            .order_by(ApiKey.created_at)
            .limit(page.limit)
            .offset(page.offset)
        )
    ).all()
    return Page[ApiKeyOut](
        items=[ApiKeyOut.model_validate(record) for record in records],
        total=int(total or 0),
    )


@router.delete(
    "/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke an API key",
)
async def revoke_api_key(
    key_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    record = await db.get(ApiKey, key_id)
    if record is None or record.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found")
    record.revoked = True
    await record_audit(
        db,
        org_id=None,
        user_id=user.id,
        action="api_key.revoke",
        resource_type="api_key",
        resource_id=record.id,
        ip=_client_ip(request),
    )
    await db.commit()
