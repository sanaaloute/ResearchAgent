"""Celery tasks for the document ingestion pipeline.

Every task catches its own exceptions and records the outcome on the
``documents`` row — failures never propagate past the task boundary.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models.document import Document, DocumentChunk
from app.models.workspace import Workspace
from app.services import indexing
from app.services.chunking import ChunkData, chunk_markdown
from app.services.parsing import parse_document
from app.services.storage import get_storage, parsed_key
from app.services.parsing.base import ParsedDocument
from app.worker.celery_app import celery_app
from app.worker.db import get_sync_session

logger = structlog.get_logger(__name__)


def _fail(session: Session, document: Document, exc: Exception) -> dict[str, Any]:
    """Mark a document failed with a helpful error and commit. Never raises."""
    document.status = "failed"
    document.error = f"{type(exc).__name__}: {exc}"
    document.chunk_count = 0
    session.commit()
    logger.error(
        "ingestion_failed",
        document_id=document.id,
        error=document.error,
    )
    return {"document_id": document.id, "status": "failed", "error": document.error}


def _parse_to_tempfile(document: Document, data: bytes) -> ParsedDocument:
    """Parse raw bytes into a ParsedDocument via a temporary file."""
    suffix = Path(document.filename).suffix or ".bin"
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as handle:
            handle.write(data)
            temp_path = Path(handle.name)
        return parse_document(temp_path, document.content_type, document.filename)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _replace_chunks(session: Session, document: Document, chunks: list[ChunkData]) -> None:
    """Replace the persisted ``document_chunks`` rows for a document."""
    session.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document.id))
    session.flush()
    for chunk in chunks:
        session.add(
            DocumentChunk(
                document_id=document.id,
                workspace_id=document.workspace_id,
                chunk_index=chunk.chunk_index,
                chunk_uid=chunk.chunk_uid,
                heading_path=chunk.heading_path,
                text=chunk.text,
                start_offset=chunk.start,
                end_offset=chunk.end,
            )
        )
    document.chunk_count = len(chunks)
    session.flush()


def _org_id_for(session: Session, document: Document) -> str:
    workspace = session.get(Workspace, document.workspace_id)
    if workspace is None:
        raise RuntimeError(f"workspace {document.workspace_id!r} not found")
    return workspace.org_id


@celery_app.task(bind=True, name="app.worker.tasks.ingest_document")
def ingest_document(self: Any, document_id: str) -> dict[str, Any]:
    """Full pipeline: parse → store parsed text → chunk → persist → embed → index."""
    session = get_sync_session()
    try:
        document = session.get(Document, document_id)
        if document is None:
            logger.error("ingestion_missing_document", document_id=document_id)
            return {"document_id": document_id, "status": "failed", "error": "document not found"}
        document.status = "parsing"
        document.error = None
        session.commit()
        try:
            storage = get_storage()
            raw = storage.read_bytes(document.stored_path)
            parsed = _parse_to_tempfile(document, raw)

            org_id = _org_id_for(session, document)
            text_path = parsed_key(
                org_id=org_id,
                workspace_id=document.workspace_id,
                document_id=document.id,
                filename=document.filename,
            )
            storage.save(text_path, parsed.text_markdown.encode("utf-8"))
            document.parsed_text_path = text_path
            document.page_count = parsed.page_count

            chunks = chunk_markdown(document.id, parsed.text_markdown)
            _replace_chunks(session, document, chunks)
            session.commit()

            warnings = indexing.index_chunks(document.workspace_id, chunks)
            for warning in warnings + parsed.warnings:
                logger.warning("ingestion_warning", document_id=document.id, warning=warning)

            document.status = "ready"
            document.error = None
            session.commit()
            logger.info(
                "ingestion_ready",
                document_id=document.id,
                chunk_count=document.chunk_count,
                page_count=document.page_count,
            )
            return {
                "document_id": document.id,
                "status": "ready",
                "chunk_count": document.chunk_count,
            }
        except Exception as exc:
            session.rollback()
            session.refresh(document)
            return _fail(session, document, exc)
    finally:
        session.close()


@celery_app.task(bind=True, name="app.worker.tasks.reindex_document")
def reindex_document(self: Any, document_id: str) -> dict[str, Any]:
    """Re-chunk and re-index from the stored parsed text (no re-parsing)."""
    session = get_sync_session()
    try:
        document = session.get(Document, document_id)
        if document is None:
            return {"document_id": document_id, "status": "failed", "error": "document not found"}
        document.status = "parsing"
        document.error = None
        session.commit()
        try:
            if not document.parsed_text_path:
                raise RuntimeError("document has no parsed text; run a full ingestion instead")
            storage = get_storage()
            text = storage.read_bytes(document.parsed_text_path).decode("utf-8")
            chunks = chunk_markdown(document.id, text)
            _replace_chunks(session, document, chunks)
            session.commit()

            warnings = indexing.index_chunks(document.workspace_id, chunks)
            for warning in warnings:
                logger.warning("reindex_warning", document_id=document.id, warning=warning)

            document.status = "ready"
            session.commit()
            logger.info("reindex_ready", document_id=document.id, chunk_count=len(chunks))
            return {
                "document_id": document.id,
                "status": "ready",
                "chunk_count": len(chunks),
            }
        except Exception as exc:
            session.rollback()
            session.refresh(document)
            return _fail(session, document, exc)
    finally:
        session.close()


@celery_app.task(bind=True, name="app.worker.tasks.delete_document_assets")
def delete_document_assets(self: Any, document_id: str) -> dict[str, Any]:
    """Remove a document's DB rows, stored files, and index entries."""
    session = get_sync_session()
    try:
        document = session.get(Document, document_id)
        if document is None:
            logger.info("delete_assets_missing_document", document_id=document_id)
            return {"document_id": document_id, "status": "deleted"}
        workspace_id = document.workspace_id
        stored_path = document.stored_path
        parsed_path = document.parsed_text_path
        try:
            indexing.delete_document(workspace_id, document_id)
        except Exception as exc:  # index cleanup failure must not block deletion
            logger.error("delete_assets_index_error", document_id=document_id, error=str(exc))
        try:
            storage = get_storage()
            storage.delete(stored_path)
            if parsed_path:
                storage.delete(parsed_path)
        except Exception as exc:
            logger.error("delete_assets_storage_error", document_id=document_id, error=str(exc))
        session.delete(document)  # chunks cascade via ORM relationship
        session.commit()
        logger.info("document_deleted", document_id=document_id)
        return {"document_id": document_id, "status": "deleted"}
    except Exception as exc:
        session.rollback()
        logger.error("delete_assets_failed", document_id=document_id, error=str(exc))
        return {"document_id": document_id, "status": "failed", "error": str(exc)}
    finally:
        session.close()
