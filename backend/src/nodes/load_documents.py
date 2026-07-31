"""Agent node: Document Ingestion Agent — load_documents.

Tool: Document Loader.
Reads UTF-8 Markdown sources, parses source metadata, and tolerates per-file
failure by recording it in failed_sources rather than aborting the batch.
"""
from __future__ import annotations

from langchain_core.runnables import RunnableConfig

from ..documents import DocumentLoadError, load_documents as _load
from ..logging_config import get_logger
from ..state.models import GraphState
from .common import make_trace, now
from .runtime import get_settings_from

log = get_logger("node.load_documents")


def load_documents(state: GraphState, config: RunnableConfig) -> dict:
    started = now()
    settings = get_settings_from(config)

    # Use prebuilt corpus: documents/chunks/index were injected at run start.
    if state.use_prebuilt_index and state.documents and state.chunks:
        log.info("load_documents.prebuilt", name=state.prebuilt_index_name)
        return {
            "trace": [
                make_trace(
                    "load_documents",
                    started,
                    detail=f"using prebuilt index {state.prebuilt_index_name}",
                )
            ],
        }

    updates: dict = {}
    try:
        documents, failures = _load(
            state.documents_input,
            simulate_failure_for=settings.simulate_source_failure,
        )
    except DocumentLoadError as exc:
        log.error("load_documents.failed", error=str(exc))
        return {
            "error": f"load_documents: {exc}",
            "status": "failed",
            "trace": [make_trace("load_documents", started, "error", error=str(exc))],
        }

    limitations = [
        f"source {f.source_id} ({f.file}) could not be read: {f.error}; "
        "claims depending on it may be missing"
        for f in failures
    ]
    if not documents:
        return {
            "error": "load_documents: every source document failed to load",
            "status": "failed",
            "failed_sources": failures,
            "limitations": limitations,
            "trace": [make_trace("load_documents", started, "error",
                                 error="no readable documents")],
        }

    updates = {
        "documents": documents,
        "failed_sources": failures,
        "limitations": limitations,
        "trace": [
            make_trace(
                "load_documents",
                started,
                detail=f"loaded {len(documents)} document(s), "
                f"{len(failures)} failure(s)",
            )
        ],
    }
    log.info("load_documents.ok", loaded=len(documents), failed=len(failures))
    return updates
