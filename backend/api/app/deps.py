"""Shared FastAPI dependencies: authentication and role-based authorization.

This module is the single seam between the HTTP layer and the RBAC model.
Authentication accepts either ``Authorization: Bearer <access_token>`` or an
``X-API-Key`` header. Authorization dependencies resolve org/workspace
memberships and enforce minimum roles from ``app.core.permissions``.

Path-parameter contract used by all routers:
  - org routes:        ``/orgs/{org_id}/...``
  - workspace routes:  ``/workspaces/{workspace_id}/...``
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import has_org_role, has_workspace_role
from app.db.session import get_db
from app.models.credentials import ApiKey
from app.models.organization import Membership, Organization
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.security import api_keys as api_key_security
from app.security.jwt import TokenError, decode_token
from app.security.revocation import is_revoked

_UNAUTHORIZED = status.HTTP_401_UNAUTHORIZED
_FORBIDDEN = status.HTTP_403_FORBIDDEN


def _unauthorized(detail: str = "invalid or missing credentials") -> HTTPException:
    return HTTPException(
        status_code=_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


@dataclass(frozen=True)
class OrgContext:
    """An organization the current user belongs to, with their role."""

    organization: Organization
    role: str


@dataclass(frozen=True)
class WorkspaceContext:
    """A workspace the current user may access, with their effective role."""

    workspace: Workspace
    role: str


async def _user_from_api_key(db: AsyncSession, key: str) -> User:
    prefix = api_key_security.key_prefix(key)
    record = (
        await db.execute(select(ApiKey).where(ApiKey.prefix == prefix))
    ).scalar_one_or_none()
    if record is None or record.revoked:
        raise _unauthorized("invalid API key")
    if not api_key_security.verify_api_key(key, record.hashed_key):
        raise _unauthorized("invalid API key")
    user = await db.get(User, record.user_id)
    if user is None or not user.is_active:
        raise _unauthorized("API key owner is inactive")
    record.last_used_at = datetime.now(timezone.utc)
    await db.commit()
    return user


async def get_current_user(
    db: AsyncSession = Depends(get_db),
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> User:
    """Resolve the authenticated user from a bearer token or an API key."""
    if x_api_key:
        return await _user_from_api_key(db, x_api_key)
    if not authorization or not authorization.lower().startswith("bearer "):
        raise _unauthorized()
    token = authorization.split(None, 1)[1]
    try:
        payload = decode_token(token, expected_type="access")
    except TokenError as exc:
        raise _unauthorized(str(exc)) from exc
    jti = payload.get("jti")
    if jti and await is_revoked(jti):
        raise _unauthorized("token has been revoked")
    user = await db.get(User, payload["sub"])
    if user is None or not user.is_active:
        raise _unauthorized("user not found or inactive")
    return user


async def get_current_superadmin(
    user: User = Depends(get_current_user),
) -> User:
    """Require the current user to be a platform superadmin."""
    if not user.is_superadmin:
        raise HTTPException(status_code=_FORBIDDEN, detail="superadmin required")
    return user


async def _org_role(db: AsyncSession, org_id: str, user: User) -> str | None:
    membership = await db.get(Membership, {"user_id": user.id, "org_id": org_id})
    return membership.role if membership else None


def require_org_role(min_role: str) -> Callable[..., Awaitable[OrgContext]]:
    """Dependency factory: require at least ``min_role`` in ``{org_id}``."""

    async def dependency(
        org_id: str,
        db: AsyncSession = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> OrgContext:
        org = await db.get(Organization, org_id)
        if org is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="organization not found")
        role = await _org_role(db, org_id, user)
        if role is None:
            if user.is_superadmin:
                role = "owner"
            else:
                raise HTTPException(status_code=_FORBIDDEN, detail="not a member of this organization")
        if not user.is_superadmin and not has_org_role(role, min_role):
            raise HTTPException(status_code=_FORBIDDEN, detail=f"requires org role {min_role!r}")
        return OrgContext(organization=org, role=role)

    return dependency


def require_workspace_role(min_role: str) -> Callable[..., Awaitable[WorkspaceContext]]:
    """Dependency factory: require at least ``min_role`` in ``{workspace_id}``.

    Org owners/admins implicitly act as workspace owners; superadmins always
    pass. Explicit workspace membership wins when present.
    """

    async def dependency(
        workspace_id: str,
        db: AsyncSession = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> WorkspaceContext:
        workspace = await db.get(Workspace, workspace_id)
        if workspace is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="workspace not found")
        if user.is_superadmin:
            return WorkspaceContext(workspace=workspace, role="owner")
        membership = await db.get(
            WorkspaceMember, {"workspace_id": workspace_id, "user_id": user.id}
        )
        if membership is not None:
            role = membership.role
        else:
            org_role = await _org_role(db, workspace.org_id, user)
            if org_role is None:
                raise HTTPException(status_code=_FORBIDDEN, detail="no access to this workspace")
            role = "owner" if has_org_role(org_role, "admin") else "viewer"
        if not has_workspace_role(role, min_role):
            raise HTTPException(status_code=_FORBIDDEN, detail=f"requires workspace role {min_role!r}")
        return WorkspaceContext(workspace=workspace, role=role)

    return dependency
