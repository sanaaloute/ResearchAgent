"""Document capability endpoints: summarize, compare, key-points, timeline,
translate, convert, and conversion downloads."""
from __future__ import annotations

import asyncio
from functools import partial
from pathlib import Path

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.usage import record_usage
from app.db.session import get_db
from app.deps import get_current_user, require_workspace_role
from app.models.document import Document, DocumentChunk
from app.models.user import User
from app.rate_limit import limiter
from app.routers.documents import require_document_role
from app.schemas.capabilities import (
    CapabilityResultOut,
    CompareRequest,
    ConvertRequest,
    ConvertResultOut,
    SummarizeRequest,
    TranslateRequest,
)
from app.services import capabilities
from app.services.convert import ConversionUnsupported, convert_markdown
from app.services.storage import build_key, get_storage

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["capabilities"])

_CONTENT_TYPES = {
    ".md": "text/markdown; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
}


async def _chunks_of(db: AsyncSession, document_id: str) -> list[DocumentChunk]:
    return (
        await db.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index)
        )
    ).all()


def _require_ready(document: Document) -> None:
    if document.status != "ready":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"document is {document.status}; capabilities require a ready document",
        )


async def _record_tokens(
    db: AsyncSession, document: Document, user: User, token_usage: dict, action: str
) -> None:
    total = int(token_usage.get("total_tokens", 0))
    if total <= 0:
        return
    from app.models.workspace import Workspace

    workspace = await db.get(Workspace, document.workspace_id)
    if workspace is None:
        return
    await record_usage(
        db,
        org_id=workspace.org_id,
        user_id=user.id,
        kind="tokens_monthly",
        amount=total,
        extra={**token_usage, "capability": action, "document_id": document.id},
    )
    await db.commit()


@router.post("/documents/{document_id}/summarize", response_model=CapabilityResultOut)
@limiter.limit("30/minute")
async def summarize(
    document_id: str,
    body: SummarizeRequest,
    request: Request,
    document: Document = Depends(require_document_role("viewer")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CapabilityResultOut:
    _require_ready(document)
    chunks = await _chunks_of(db, document.id)
    result = await asyncio.to_thread(
        partial(capabilities.summarize_document, user, document, chunks, body.style)
    )
    await _record_tokens(db, document, user, result.token_usage, "summarize")
    return CapabilityResultOut(**result.model_dump())


@router.post("/workspaces/{workspace_id}/compare", response_model=CapabilityResultOut)
@limiter.limit("20/minute")
async def compare(
    workspace_id: str,
    body: CompareRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    context=Depends(require_workspace_role("viewer")),
) -> CapabilityResultOut:
    documents: list[Document] = []
    chunks_by_document: dict[str, list[DocumentChunk]] = {}
    for document_id in body.document_ids:
        document = await db.get(Document, document_id)
        if document is None or document.workspace_id != workspace_id:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, detail=f"document {document_id} not found in workspace"
            )
        _require_ready(document)
        documents.append(document)
        chunks_by_document[document.id] = await _chunks_of(db, document.id)
    result = await asyncio.to_thread(
        partial(capabilities.compare_documents, user, documents, chunks_by_document, body.aspects)
    )
    if documents:
        await _record_tokens(db, documents[0], user, result.token_usage, "compare")
    return CapabilityResultOut(**result.model_dump())


@router.post("/documents/{document_id}/key-points", response_model=CapabilityResultOut)
@limiter.limit("30/minute")
async def key_points(
    document_id: str,
    request: Request,
    document: Document = Depends(require_document_role("viewer")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CapabilityResultOut:
    _require_ready(document)
    chunks = await _chunks_of(db, document.id)
    result = await asyncio.to_thread(
        partial(capabilities.extract_key_points, user, document, chunks)
    )
    await _record_tokens(db, document, user, result.token_usage, "key_points")
    return CapabilityResultOut(**result.model_dump())


@router.post("/documents/{document_id}/timeline", response_model=CapabilityResultOut)
@limiter.limit("30/minute")
async def timeline(
    document_id: str,
    request: Request,
    document: Document = Depends(require_document_role("viewer")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CapabilityResultOut:
    _require_ready(document)
    chunks = await _chunks_of(db, document.id)
    result = await asyncio.to_thread(
        partial(capabilities.extract_timeline, user, document, chunks)
    )
    await _record_tokens(db, document, user, result.token_usage, "timeline")
    return CapabilityResultOut(**result.model_dump())


@router.post("/documents/{document_id}/translate", response_model=CapabilityResultOut)
@limiter.limit("10/minute")
async def translate(
    document_id: str,
    body: TranslateRequest,
    request: Request,
    document: Document = Depends(require_document_role("viewer")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CapabilityResultOut:
    _require_ready(document)
    if not document.parsed_text_path:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="document has no parsed text")
    storage = get_storage()
    markdown_text = storage.read_bytes(document.parsed_text_path).decode("utf-8")
    result = await asyncio.to_thread(
        partial(
            capabilities.translate_document,
            user,
            document,
            markdown_text,
            body.target_language,
        )
    )
    await _record_tokens(db, document, user, result.token_usage, "translate")
    return CapabilityResultOut(**result.model_dump())


@router.post("/documents/{document_id}/convert", response_model=ConvertResultOut)
@limiter.limit("10/minute")
async def convert(
    document_id: str,
    body: ConvertRequest,
    request: Request,
    document: Document = Depends(require_document_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> ConvertResultOut:
    """Deterministic conversion of the parsed markdown (no LLM)."""
    _require_ready(document)
    if not document.parsed_text_path:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="document has no parsed text")
    storage = get_storage()
    markdown_text = storage.read_bytes(document.parsed_text_path).decode("utf-8")
    title = Path(document.filename).stem
    try:
        data, extension, _content_type = await asyncio.to_thread(
            convert_markdown, markdown_text, body.target_format, title
        )
    except ConversionUnsupported as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    from app.models.workspace import Workspace

    workspace = await db.get(Workspace, document.workspace_id)
    key = build_key(
        "exports",
        org_id=workspace.org_id if workspace else "unknown",
        workspace_id=document.workspace_id,
        document_id=document.id,
        filename=f"{title}{extension}",
    )
    storage.save(key, data)
    logger.info("document_converted", document_id=document.id, target=body.target_format)
    return ConvertResultOut(
        download_url=f"/api/v1/documents/{document.id}/download?key={key}",
        target_format=body.target_format,
    )


@router.get("/documents/{document_id}/download")
async def download_conversion(
    document_id: str,
    key: str = Query(min_length=1),
    document: Document = Depends(require_document_role("viewer")),
) -> Response:
    """Download a previously generated conversion (key is access-checked)."""
    parts = key.split("/")
    if len(parts) != 5 or parts[0] != "exports" or parts[3] != document.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="invalid download key")
    storage = get_storage()
    try:
        data = storage.read_bytes(key)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="file not found") from exc
    extension = Path(key).suffix.lower()
    content_type = _CONTENT_TYPES.get(extension, "application/octet-stream")
    return Response(
        content=data,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{parts[-1]}"'},
    )
