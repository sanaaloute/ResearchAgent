"""Bridge between SaaS workspace corpora and the LangGraph research core.

Runs inside Celery workers (synchronous). A workspace's READY documents are
materialized into a temporary directory of Markdown files carrying the
metadata blockquote header the core's document loader expects, so source IDs
stay stable and every citation points at a real workspace document.
"""
from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.folder import Folder
from app.models.research import Report, ResearchRun
from app.services.storage import get_storage

logger = structlog.get_logger(__name__)

_STATUS_MAP = {
    "waiting_review": "awaiting_review",
    "completed": "completed",
    "partial": "partial",
    "failed": "failed",
}


def source_id_for(document: Document) -> str:
    """Stable citation source ID for a workspace document."""
    return f"doc-{document.id}"


def corpus_index_namespace(workspace_id: str, documents: list[Document]) -> str:
    """Stable, content-derived retrieval-index namespace for a corpus.

    Repeat runs over an unchanged corpus resolve to the same namespace, so
    the worker's in-process index registry skips re-embedding; any document
    update or membership change yields a new namespace.
    """
    material = json.dumps(
        sorted(
            (
                doc.id,
                doc.updated_at.isoformat() if doc.updated_at else "",
            )
            for doc in documents
        )
    )
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]
    return f"ws-{workspace_id}-{digest}"


def _expand_folder_ids(
    session: Session, workspace_id: str, folder_ids: list[str]
) -> set[str]:
    """Return ``folder_ids`` plus all descendant folder ids (iterative BFS).

    Raises ``ValueError`` when a requested folder does not exist in the
    workspace.
    """
    all_ids: set[str] = set()
    frontier = list(dict.fromkeys(folder_ids))
    while frontier:
        rows = session.scalars(
            select(Folder).where(
                Folder.id.in_(frontier), Folder.workspace_id == workspace_id
            )
        ).all()
        found = {folder.id for folder in rows}
        missing = [folder_id for folder_id in frontier if folder_id not in found]
        if missing:
            raise ValueError(
                f"folder {missing[0]} not found in this workspace"
            )
        all_ids.update(found)
        frontier = [
            folder.id
            for folder in session.scalars(
                select(Folder).where(
                    Folder.parent_id.in_(list(found)),
                    Folder.workspace_id == workspace_id,
                )
            ).all()
            if folder.id not in all_ids
        ]
    return all_ids


def _select_documents(
    session: Session,
    workspace_id: str,
    document_ids: list[str] | None,
    folder_ids: list[str] | None,
) -> list[Document]:
    """Resolve the corpus for a run, honoring an optional selection.

    Without a selection, every READY document of the workspace is used
    (unchanged behavior). With a selection, explicitly requested documents
    must belong to the workspace and be READY; folder ids expand to all
    descendant folders' READY documents. Raises ``ValueError`` with a clear
    message on any violation or an empty selection.
    """
    if document_ids is None and folder_ids is None:
        return list(
            session.scalars(
                select(Document).where(
                    Document.workspace_id == workspace_id,
                    Document.status == "ready",
                    Document.parsed_text_path.is_not(None),
                )
            ).all()
        )

    selected_ids: list[str] = []
    if document_ids:
        rows = session.scalars(
            select(Document).where(Document.id.in_(document_ids))
        ).all()
        by_id = {document.id: document for document in rows}
        for document_id in document_ids:
            document = by_id.get(document_id)
            if document is None or document.workspace_id != workspace_id:
                raise ValueError(f"document {document_id} not found in this workspace")
            if document.status != "ready":
                raise ValueError(
                    f"document {document_id} is not ready (status: {document.status})"
                )
            selected_ids.append(document_id)
    if folder_ids:
        folder_id_set = _expand_folder_ids(session, workspace_id, folder_ids)
        folder_docs = session.scalars(
            select(Document.id).where(
                Document.folder_id.in_(list(folder_id_set)),
                Document.workspace_id == workspace_id,
                Document.status == "ready",
                Document.parsed_text_path.is_not(None),
            )
        ).all()
        selected_ids.extend(folder_docs)

    unique_ids = list(dict.fromkeys(selected_ids))
    if not unique_ids:
        raise ValueError("no ready documents in selection")
    return list(
        session.scalars(
            select(Document).where(
                Document.id.in_(unique_ids),
                Document.status == "ready",
                Document.parsed_text_path.is_not(None),
            )
        ).all()
    )


def materialize_workspace_corpus(
    session: Session,
    workspace_id: str,
    document_ids: list[str] | None = None,
    folder_ids: list[str] | None = None,
) -> tuple[tempfile.TemporaryDirectory, list[str], int, str]:
    """Write READY documents as loader-compatible .md files to a temp dir.

    When ``document_ids``/``folder_ids`` are given the corpus is restricted
    to that selection (see ``_select_documents``); the returned index
    namespace is derived from the final selected documents, so repeat runs
    over the same selection reuse the retrieval index.

    Returns ``(tmpdir_handle, documents_input, doc_count, index_namespace)`` —
    the caller must keep the handle alive for the duration of the graph run.
    """
    documents = _select_documents(session, workspace_id, document_ids, folder_ids)
    tmpdir = tempfile.TemporaryDirectory(prefix=f"ws-{workspace_id[:8]}-")
    storage = get_storage()
    count = 0
    for document in documents:
        parsed = storage.read_bytes(document.parsed_text_path).decode("utf-8")
        created = document.created_at.date().isoformat() if document.created_at else ""
        header = (
            f"> source_id: {source_id_for(document)}\n"
            f"> 文档版本: 1.0\n"
            f"> 发布日期: {created}\n"
            f"> 文档性质: 用户上传文档\n\n"
            f"# {Path(document.filename).stem}\n\n"
        )
        path = Path(tmpdir.name) / f"{source_id_for(document)}.md"
        path.write_text(header + parsed, encoding="utf-8")
        count += 1
    return tmpdir, [tmpdir.name], count, corpus_index_namespace(workspace_id, list(documents))


def map_payload_status(payload: dict[str, Any]) -> str:
    """Map a core run payload status onto the SaaS run status vocabulary."""
    return _STATUS_MAP.get(str(payload.get("status", "")), "running")


def apply_payload_to_run(run: ResearchRun, payload: dict[str, Any]) -> None:
    """Persist a core run payload onto the research_runs row."""
    state = payload.get("state", {})
    run.status = map_payload_status(payload)
    run.report_markdown = state.get("markdown") or run.report_markdown
    run.claims = state.get("claims") or []
    run.limitations = state.get("limitations") or []
    run.trace = {
        "execution_trace": state.get("execution_trace") or [],
        "quality_issues": state.get("quality_issues") or [],
        "citation_issues": state.get("citation_issues") or [],
        "failed_sources": state.get("failed_sources") or [],
    }
    run.error = state.get("error")


def upsert_report(session: Session, run: ResearchRun) -> Report | None:
    """Create/update the reports row for a finished run."""
    if run.status not in ("completed", "partial") or not run.report_markdown:
        return None
    report = run.report
    if report is None:
        report = Report(workspace_id=run.workspace_id, run_id=run.id, title="", markdown="")
        session.add(report)
    report.title = run.question[:500]
    report.markdown = run.report_markdown
    report.claims = run.claims
    session.flush()
    return report
