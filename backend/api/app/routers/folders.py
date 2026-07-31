"""Folders API: nested document folders within a workspace.

Implements the ``/workspaces/{wid}/folders`` and ``/folders/{id}`` sections
of the API contract. Folders are organizational only: deleting a folder is
refused while it still holds documents or subfolders (409), so documents are
never implicitly moved or removed.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable

import structlog
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import has_org_role, has_workspace_role
from app.db.session import get_db
from app.deps import WorkspaceContext, get_current_user, require_workspace_role
from app.models.document import Document
from app.models.folder import Folder
from app.models.organization import Membership
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.schemas.folders import FolderCreate, FolderOut, FolderUpdate

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["folders"])

_CONFLICT = status.HTTP_409_CONFLICT


# ---------------------------------------------------------------------------
# Authorization helpers
# ---------------------------------------------------------------------------
def require_folder_role(min_role: str) -> Callable[..., Awaitable[Folder]]:
    """Dependency factory: load ``{folder_id}`` and require a workspace role.

    Mirrors ``routers.documents.require_document_role`` for routes addressed
    by folder id (the workspace is resolved through the row).
    """

    async def dependency(
        folder_id: str,
        db: AsyncSession = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> Folder:
        folder = await db.get(Folder, folder_id)
        if folder is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="folder not found"
            )
        if user.is_superadmin:
            return folder
        membership = await db.get(
            WorkspaceMember, {"workspace_id": folder.workspace_id, "user_id": user.id}
        )
        if membership is not None:
            role = membership.role
        else:
            workspace = await db.get(Workspace, folder.workspace_id)
            org_role = None
            if workspace is not None:
                org_membership = await db.get(
                    Membership, {"user_id": user.id, "org_id": workspace.org_id}
                )
                org_role = org_membership.role if org_membership else None
            if org_role is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="no access to this workspace",
                )
            role = "owner" if has_org_role(org_role, "admin") else "viewer"
        if not has_workspace_role(role, min_role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"requires workspace role {min_role!r}",
            )
        return folder

    return dependency


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------
async def _load_parent(
    db: AsyncSession, workspace_id: str, parent_id: str | None
) -> Folder | None:
    """Resolve ``parent_id`` inside the workspace; 404 when it does not exist."""
    if parent_id is None:
        return None
    parent = await db.get(Folder, parent_id)
    if parent is None or parent.workspace_id != workspace_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="parent folder not found"
        )
    return parent


async def _check_name_available(
    db: AsyncSession,
    workspace_id: str,
    parent_id: str | None,
    name: str,
    exclude_id: str | None = None,
) -> None:
    """409 when a sibling folder already carries ``name``.

    Done in code (not only via the unique constraint) because NULL parent_ids
    are treated as distinct by both sqlite and postgres, so root-folder name
    uniqueness cannot rely on the constraint.
    """
    query = select(Folder.id).where(
        Folder.workspace_id == workspace_id, Folder.name == name
    )
    if parent_id is None:
        query = query.where(Folder.parent_id.is_(None))
    else:
        query = query.where(Folder.parent_id == parent_id)
    if exclude_id is not None:
        query = query.where(Folder.id != exclude_id)
    existing = (await db.execute(query)).scalars().first()
    if existing is not None:
        raise HTTPException(
            status_code=_CONFLICT,
            detail=f"a folder named {name!r} already exists here",
        )


async def _check_move_cycle(db: AsyncSession, folder: Folder, new_parent_id: str) -> None:
    """400 when moving ``folder`` under ``new_parent_id`` would create a cycle."""
    current_id: str | None = new_parent_id
    while current_id is not None:
        if current_id == folder.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="cannot move a folder into itself or its descendants",
            )
        current = await db.get(Folder, current_id)
        current_id = current.parent_id if current is not None else None


# ---------------------------------------------------------------------------
# Workspace-scoped routes
# ---------------------------------------------------------------------------
@router.get(
    "/workspaces/{workspace_id}/folders",
    response_model=list[FolderOut],
)
async def list_folders(
    workspace_id: str,
    context: WorkspaceContext = Depends(require_workspace_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[FolderOut]:
    """List all folders of a workspace as a flat array."""
    rows = (
        await db.execute(
            select(Folder)
            .where(Folder.workspace_id == workspace_id)
            .order_by(Folder.created_at)
        )
    ).scalars().all()
    return [FolderOut.model_validate(row) for row in rows]


@router.post(
    "/workspaces/{workspace_id}/folders",
    response_model=FolderOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_folder(
    workspace_id: str,
    payload: FolderCreate,
    context: WorkspaceContext = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
) -> Folder:
    """Create a folder at the workspace root or under ``parent_id``."""
    await _load_parent(db, workspace_id, payload.parent_id)
    await _check_name_available(db, workspace_id, payload.parent_id, payload.name)
    folder = Folder(
        workspace_id=workspace_id, parent_id=payload.parent_id, name=payload.name
    )
    db.add(folder)
    await db.commit()
    logger.info(
        "folder_created",
        folder_id=folder.id,
        workspace_id=workspace_id,
        parent_id=payload.parent_id,
    )
    return folder


# ---------------------------------------------------------------------------
# Folder-addressed routes
# ---------------------------------------------------------------------------
@router.patch("/folders/{folder_id}", response_model=FolderOut)
async def update_folder(
    payload: FolderUpdate,
    folder: Folder = Depends(require_folder_role("editor")),
    db: AsyncSession = Depends(get_db),
) -> Folder:
    """Rename and/or move a folder (``parent_id: null`` moves it to the root)."""
    new_parent_id = folder.parent_id
    if "parent_id" in payload.model_fields_set and payload.parent_id != folder.parent_id:
        new_parent_id = payload.parent_id
        await _load_parent(db, folder.workspace_id, new_parent_id)
        if new_parent_id is not None:
            await _check_move_cycle(db, folder, new_parent_id)
    new_name = payload.name if payload.name is not None else folder.name
    if new_name != folder.name or new_parent_id != folder.parent_id:
        await _check_name_available(
            db, folder.workspace_id, new_parent_id, new_name, exclude_id=folder.id
        )
        folder.name = new_name
        folder.parent_id = new_parent_id
        await db.commit()
        logger.info("folder_updated", folder_id=folder.id)
    return folder


@router.delete("/folders/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_folder(
    folder: Folder = Depends(require_folder_role("editor")),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Delete an empty folder; 409 when it holds documents or subfolders."""
    has_subfolder = (
        await db.execute(select(Folder.id).where(Folder.parent_id == folder.id))
    ).scalars().first()
    if has_subfolder is not None:
        raise HTTPException(
            status_code=_CONFLICT, detail="folder contains subfolders"
        )
    has_document = (
        await db.execute(select(Document.id).where(Document.folder_id == folder.id))
    ).scalars().first()
    if has_document is not None:
        raise HTTPException(
            status_code=_CONFLICT, detail="folder contains documents"
        )
    await db.delete(folder)
    await db.commit()
    logger.info("folder_deleted", folder_id=folder.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
