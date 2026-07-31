"""Documents API: upload, list, get, preview, reindex, delete.

Implements the ``/workspaces/{wid}/documents`` and ``/documents/{id}``
sections of the API contract.  Uploads are ingested asynchronously via the
Celery task ``ingest_document`` (``CELERY_TASK_ALWAYS_EAGER=true`` runs the
pipeline inline for tests/dev); status polling is by plain GET.

NOT wired into ``app/main.py`` yet — include this router there with the
``/api/v1`` prefix.
"""
from __future__ import annotations

import math
import mimetypes
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

import structlog
from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.permissions import has_org_role, has_workspace_role
from app.core.usage import QuotaExceeded, check_quota, record_usage
from app.db.session import get_db
from app.deps import WorkspaceContext, get_current_user, require_workspace_role
from app.models.document import Document, DocumentChunk
from app.models.folder import Folder
from app.models.organization import Membership
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.schemas.documents import (
    ChunkOut,
    DocumentListOut,
    DocumentOut,
    DocumentPreviewOut,
    DocumentsMove,
    DocumentsMoveOut,
)
from app.services.parsing import (
    ParseError,
    SUPPORTED_EXTENSIONS,
    extension_allowed,
    verify_bytes,
)
from app.services.storage import get_storage, original_key, sanitize_filename
from app.services.virus_scan import VirusDetected, VirusScanError, scan_file
from app.worker.tasks import delete_document_assets, ingest_document, reindex_document

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["documents"])

_UNPROCESSABLE = 422


# ---------------------------------------------------------------------------
# Authorization helpers
# ---------------------------------------------------------------------------
def require_document_role(
    min_role: str,
) -> Callable[..., Awaitable[Document]]:
    """Dependency factory: load ``{document_id}`` and require a workspace role.

    Mirrors ``deps.require_workspace_role`` for routes addressed by document
    id instead of workspace id (the workspace is resolved through the row).
    """

    async def dependency(
        document_id: str,
        db: AsyncSession = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> Document:
        document = await db.get(Document, document_id)
        if document is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="document not found"
            )
        if user.is_superadmin:
            return document
        membership = await db.get(
            WorkspaceMember, {"workspace_id": document.workspace_id, "user_id": user.id}
        )
        if membership is not None:
            role = membership.role
        else:
            workspace = await db.get(Workspace, document.workspace_id)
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
        return document

    return dependency


# ---------------------------------------------------------------------------
# Upload helpers
# ---------------------------------------------------------------------------
def _content_type_for(filename: str, declared: str | None) -> str:
    if declared and declared != "application/octet-stream":
        return declared
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


async def _validate_upload(file: UploadFile) -> tuple[bytes, str]:
    """Validate extension, size, and magic bytes; returns (content, filename)."""
    settings = get_settings()
    filename = sanitize_filename(file.filename or "upload")
    if not extension_allowed(filename):
        raise HTTPException(
            status_code=_UNPROCESSABLE,
            detail=(
                f"unsupported file type for {filename!r}; allowed: "
                f"{', '.join(SUPPORTED_EXTENSIONS)}"
            ),
        )
    content = await file.read()
    max_bytes = settings.max_upload_mb * 1024 * 1024
    if not content:
        raise HTTPException(status_code=_UNPROCESSABLE, detail="empty file")
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"file exceeds the {settings.max_upload_mb} MB upload limit",
        )
    try:
        verify_bytes(content, filename)
    except ParseError as exc:
        raise HTTPException(status_code=_UNPROCESSABLE, detail=str(exc)) from exc
    return content, filename


def _virus_scan(content: bytes, filename: str) -> None:
    """Scan upload bytes via the virus-scan hook (no-op without ClamAV)."""
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=Path(filename).suffix) as handle:
            handle.write(content)
            temp_path = Path(handle.name)
        scan_file(temp_path)
    except VirusDetected as exc:
        raise HTTPException(status_code=_UNPROCESSABLE, detail=str(exc)) from exc
    except VirusScanError as exc:
        logger.error("virus_scan_unavailable", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"virus scanner unavailable: {exc}",
        ) from exc
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


async def _enforce_quotas(db: AsyncSession, org_id: str, size_bytes: int) -> None:
    """Raise 402 when the org plan does not allow this upload."""
    size_mb = max(1, math.ceil(size_bytes / (1024 * 1024)))
    try:
        await check_quota(db, org_id, "documents", 1)
        await check_quota(db, org_id, "storage_mb", size_mb)
    except QuotaExceeded as exc:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=str(exc),
        ) from exc


# ---------------------------------------------------------------------------
# Workspace-scoped routes
# ---------------------------------------------------------------------------
@router.post(
    "/workspaces/{workspace_id}/documents",
    response_model=DocumentOut,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    workspace_id: str,
    file: UploadFile = File(...),
    context: WorkspaceContext = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Document:
    """Upload a document and dispatch asynchronous ingestion."""
    content, filename = await _validate_upload(file)
    _virus_scan(content, filename)

    org_id = context.workspace.org_id
    await _enforce_quotas(db, org_id, len(content))

    document = Document(
        workspace_id=workspace_id,
        uploader_id=user.id,
        filename=filename,
        stored_path="",  # set once the id is known
        content_type=_content_type_for(filename, file.content_type),
        size_bytes=len(content),
        status="uploaded",
    )
    db.add(document)
    await db.flush()

    key = original_key(
        org_id=org_id,
        workspace_id=workspace_id,
        document_id=document.id,
        filename=filename,
    )
    document.stored_path = get_storage().save(key, content)

    await record_usage(db, org_id=org_id, user_id=user.id, kind="documents", amount=1)
    await record_usage(
        db,
        org_id=org_id,
        user_id=user.id,
        kind="storage_mb",
        amount=max(1, math.ceil(len(content) / (1024 * 1024))),
    )
    await db.commit()

    ingest_document.delay(document.id)
    await db.refresh(document)  # eager mode: reflect the task's final status
    logger.info(
        "document_uploaded",
        document_id=document.id,
        workspace_id=workspace_id,
        filename=filename,
        size_bytes=len(content),
    )
    return document


@router.get(
    "/workspaces/{workspace_id}/documents",
    response_model=DocumentListOut,
)
async def list_documents(
    workspace_id: str,
    limit: int = 50,
    offset: int = 0,
    folder_id: str | None = None,
    q: str | None = None,
    sort: str = "created_at_desc",
    context: WorkspaceContext = Depends(require_workspace_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> DocumentListOut:
    """List workspace documents, paginated (``limit``/``offset``).

    Filters: ``folder_id`` (``root`` = documents outside any folder, omitted
    = all), ``q`` (case-insensitive filename substring), ``sort``
    (``created_at_desc`` default, ``name_asc``, ``size_desc``).
    """
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    orderings = {
        "created_at_desc": Document.created_at.desc(),
        "name_asc": func.lower(Document.filename).asc(),
        "size_desc": Document.size_bytes.desc(),
    }
    if sort not in orderings:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"invalid sort {sort!r}; allowed: {', '.join(orderings)}",
        )
    filters = [Document.workspace_id == workspace_id]
    if folder_id == "root":
        filters.append(Document.folder_id.is_(None))
    elif folder_id is not None:
        filters.append(Document.folder_id == folder_id)
    if q:
        filters.append(Document.filename.ilike(f"%{q}%"))
    total = await db.scalar(select(func.count(Document.id)).where(*filters))
    rows = (
        await db.execute(
            select(Document)
            .where(*filters)
            .order_by(orderings[sort])
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    return DocumentListOut(
        items=[DocumentOut.model_validate(row) for row in rows],
        total=int(total or 0),
    )


@router.post(
    "/workspaces/{workspace_id}/documents/move",
    response_model=DocumentsMoveOut,
)
async def move_documents(
    workspace_id: str,
    payload: DocumentsMove,
    context: WorkspaceContext = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
) -> DocumentsMoveOut:
    """Move documents into a folder (``folder_id: null`` = workspace root)."""
    if payload.folder_id is not None:
        folder = await db.get(Folder, payload.folder_id)
        if folder is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="folder not found"
            )
        if folder.workspace_id != workspace_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="target folder belongs to another workspace",
            )
    rows = (
        await db.execute(select(Document).where(Document.id.in_(payload.document_ids)))
    ).scalars().all()
    by_id = {document.id: document for document in rows}
    for document_id in payload.document_ids:
        document = by_id.get(document_id)
        if document is None or document.workspace_id != workspace_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"document {document_id} not found in this workspace",
            )
    for document_id in payload.document_ids:
        by_id[document_id].folder_id = payload.folder_id
    await db.commit()
    logger.info(
        "documents_moved",
        workspace_id=workspace_id,
        folder_id=payload.folder_id,
        count=len(payload.document_ids),
    )
    return DocumentsMoveOut(moved=len(payload.document_ids))


# ---------------------------------------------------------------------------
# Document-addressed routes
# ---------------------------------------------------------------------------
@router.get("/documents/{document_id}", response_model=DocumentOut)
async def get_document(
    document: Document = Depends(require_document_role("viewer")),
) -> Document:
    """Get one document (also the status-polling endpoint)."""
    return document


@router.get("/documents/{document_id}/preview", response_model=DocumentPreviewOut)
async def preview_document(
    document: Document = Depends(require_document_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> DocumentPreviewOut:
    """Return the parsed markdown text plus the chunk list."""
    parsed_markdown: str | None = None
    if document.parsed_text_path:
        try:
            parsed_markdown = (
                get_storage().read_bytes(document.parsed_text_path).decode("utf-8")
            )
        except Exception as exc:
            logger.warning(
                "preview_parsed_text_unreadable", document_id=document.id, error=str(exc)
            )
    chunks = (
        await db.execute(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document.id)
            .order_by(DocumentChunk.chunk_index)
        )
    ).scalars().all()
    return DocumentPreviewOut(
        document=DocumentOut.model_validate(document),
        parsed_markdown=parsed_markdown,
        chunks=[ChunkOut.model_validate(chunk) for chunk in chunks],
    )


@router.post(
    "/documents/{document_id}/reindex",
    response_model=DocumentOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def reindex(
    document: Document = Depends(require_document_role("editor")),
    db: AsyncSession = Depends(get_db),
) -> Document:
    """Re-chunk and re-index a document from its stored parsed text."""
    document.status = "parsing"
    document.error = None
    await db.commit()
    reindex_document.delay(document.id)
    await db.refresh(document)  # eager mode: reflect the task's final status
    logger.info("document_reindex_dispatched", document_id=document.id)
    return document


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document: Document = Depends(require_document_role("editor")),
) -> Response:
    """Delete a document: DB rows, stored files, and index vectors."""
    delete_document_assets.delay(document.id)
    logger.info("document_delete_dispatched", document_id=document.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
