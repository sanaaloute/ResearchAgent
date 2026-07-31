"""Workspace routes: CRUD within an org and workspace membership management."""
from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.permissions import org_role_can
from app.db.session import get_db
from app.deps import WorkspaceContext, get_current_user, require_workspace_role
from app.models.organization import Membership, Organization
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.schemas.common import Page, PageParams
from app.schemas.workspaces import (
    WorkspaceCreate,
    WorkspaceMemberAdd,
    WorkspaceMemberOut,
    WorkspaceMemberUpdate,
    WorkspaceOut,
    WorkspaceUpdate,
)

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["workspaces"])

_CONFLICT = status.HTTP_409_CONFLICT


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("", response_model=Page[WorkspaceOut], summary="List workspaces of an organization")
async def list_workspaces(
    org_id: str,
    page: PageParams = Depends(),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Page[WorkspaceOut]:
    membership = await db.get(Membership, {"user_id": user.id, "org_id": org_id})
    if membership is None and not user.is_superadmin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="not a member of this organization"
        )
    total = await db.scalar(
        select(func.count()).select_from(Workspace).where(Workspace.org_id == org_id)
    )
    workspaces = (
        await db.scalars(
            select(Workspace)
            .where(Workspace.org_id == org_id)
            .order_by(Workspace.created_at)
            .limit(page.limit)
            .offset(page.offset)
        )
    ).all()
    return Page[WorkspaceOut](
        items=[WorkspaceOut.model_validate(ws) for ws in workspaces], total=int(total or 0)
    )


@router.post(
    "",
    response_model=WorkspaceOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a workspace (creator becomes workspace owner)",
)
async def create_workspace(
    payload: WorkspaceCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Workspace:
    org = await db.get(Organization, payload.org_id)
    if org is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="organization not found")
    membership = await db.get(Membership, {"user_id": user.id, "org_id": payload.org_id})
    role = membership.role if membership else "owner"
    if membership is None and not user.is_superadmin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="not a member of this organization"
        )
    if not org_role_can("create_workspace", role, is_superadmin=user.is_superadmin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="your organization role cannot create workspaces",
        )
    workspace = Workspace(
        org_id=payload.org_id,
        name=payload.name,
        description=payload.description or "",
    )
    db.add(workspace)
    await db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="owner"))
    await record_audit(
        db,
        org_id=payload.org_id,
        user_id=user.id,
        action="workspace.create",
        resource_type="workspace",
        resource_id=workspace.id,
        ip=_client_ip(request),
    )
    await db.commit()
    return workspace


@router.get("/{workspace_id}", response_model=WorkspaceOut, summary="Get a workspace")
async def get_workspace(
    ctx: WorkspaceContext = Depends(require_workspace_role("viewer")),
) -> Workspace:
    return ctx.workspace


@router.patch("/{workspace_id}", response_model=WorkspaceOut, summary="Update a workspace")
async def update_workspace(
    payload: WorkspaceUpdate,
    request: Request,
    ctx: WorkspaceContext = Depends(require_workspace_role("owner")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Workspace:
    workspace = ctx.workspace
    if payload.name is not None:
        workspace.name = payload.name
    if payload.description is not None:
        workspace.description = payload.description
    await record_audit(
        db,
        org_id=workspace.org_id,
        user_id=user.id,
        action="workspace.update",
        resource_type="workspace",
        resource_id=workspace.id,
        ip=_client_ip(request),
    )
    await db.commit()
    return workspace


@router.delete(
    "/{workspace_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a workspace",
)
async def delete_workspace(
    request: Request,
    ctx: WorkspaceContext = Depends(require_workspace_role("owner")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    workspace = ctx.workspace
    await db.delete(workspace)
    await record_audit(
        db,
        org_id=workspace.org_id,
        user_id=user.id,
        action="workspace.delete",
        resource_type="workspace",
        resource_id=workspace.id,
        ip=_client_ip(request),
    )
    await db.commit()


@router.get(
    "/{workspace_id}/members",
    response_model=list[WorkspaceMemberOut],
    summary="List workspace members",
)
async def list_workspace_members(
    workspace_id: str,
    ctx: WorkspaceContext = Depends(require_workspace_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[WorkspaceMemberOut]:
    rows = (
        await db.execute(
            select(WorkspaceMember, User)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(WorkspaceMember.workspace_id == workspace_id)
            .order_by(WorkspaceMember.created_at)
        )
    ).all()
    return [
        WorkspaceMemberOut(
            user_id=member.user_id,
            email=member_user.email,
            full_name=member_user.full_name,
            role=member.role,
            created_at=member.created_at,
        )
        for member, member_user in rows
    ]


@router.post(
    "/{workspace_id}/members",
    response_model=WorkspaceMemberOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a workspace member",
)
async def add_workspace_member(
    workspace_id: str,
    payload: WorkspaceMemberAdd,
    request: Request,
    ctx: WorkspaceContext = Depends(require_workspace_role("owner")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> WorkspaceMemberOut:
    org_membership = await db.get(
        Membership, {"user_id": payload.user_id, "org_id": ctx.workspace.org_id}
    )
    if org_membership is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="user is not a member of this organization",
        )
    existing = await db.get(
        WorkspaceMember, {"workspace_id": workspace_id, "user_id": payload.user_id}
    )
    if existing is not None:
        raise HTTPException(status_code=_CONFLICT, detail="user is already a workspace member")
    member = WorkspaceMember(
        workspace_id=workspace_id, user_id=payload.user_id, role=payload.role
    )
    db.add(member)
    await db.flush()
    await record_audit(
        db,
        org_id=ctx.workspace.org_id,
        user_id=user.id,
        action="workspace.member.add",
        resource_type="workspace",
        resource_id=workspace_id,
        extra={"member_user_id": payload.user_id, "role": payload.role},
        ip=_client_ip(request),
    )
    await db.commit()
    target = await db.get(User, payload.user_id)
    return WorkspaceMemberOut(
        user_id=payload.user_id,
        email=target.email if target else "",
        full_name=target.full_name if target else "",
        role=member.role,
        created_at=member.created_at,
    )


@router.patch(
    "/{workspace_id}/members/{user_id}",
    response_model=WorkspaceMemberOut,
    summary="Change a workspace member's role",
)
async def update_workspace_member(
    workspace_id: str,
    user_id: str,
    payload: WorkspaceMemberUpdate,
    request: Request,
    ctx: WorkspaceContext = Depends(require_workspace_role("owner")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> WorkspaceMemberOut:
    member = await db.get(WorkspaceMember, {"workspace_id": workspace_id, "user_id": user_id})
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="workspace member not found"
        )
    if member.role == "owner" and payload.role != "owner":
        owners = await db.scalar(
            select(func.count())
            .select_from(WorkspaceMember)
            .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.role == "owner")
        )
        if int(owners or 0) <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="cannot demote the last workspace owner",
            )
    member.role = payload.role
    await db.flush()
    await record_audit(
        db,
        org_id=ctx.workspace.org_id,
        user_id=user.id,
        action="workspace.member.update_role",
        resource_type="workspace",
        resource_id=workspace_id,
        extra={"member_user_id": user_id, "role": payload.role},
        ip=_client_ip(request),
    )
    await db.commit()
    target = await db.get(User, user_id)
    return WorkspaceMemberOut(
        user_id=user_id,
        email=target.email if target else "",
        full_name=target.full_name if target else "",
        role=member.role,
        created_at=member.created_at,
    )


@router.delete(
    "/{workspace_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a workspace member",
)
async def remove_workspace_member(
    workspace_id: str,
    user_id: str,
    request: Request,
    ctx: WorkspaceContext = Depends(require_workspace_role("owner")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    member = await db.get(WorkspaceMember, {"workspace_id": workspace_id, "user_id": user_id})
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="workspace member not found"
        )
    if member.role == "owner":
        owners = await db.scalar(
            select(func.count())
            .select_from(WorkspaceMember)
            .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.role == "owner")
        )
        if int(owners or 0) <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="cannot remove the last workspace owner",
            )
    await db.delete(member)
    await record_audit(
        db,
        org_id=ctx.workspace.org_id,
        user_id=user.id,
        action="workspace.member.remove",
        resource_type="workspace",
        resource_id=workspace_id,
        extra={"member_user_id": user_id},
        ip=_client_ip(request),
    )
    await db.commit()
