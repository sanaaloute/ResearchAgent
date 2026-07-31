"""Agent node: Document Ingestion Agent — chunk_documents.

Tool: Heading-Aware Chunker.
Splits loaded documents at heading boundaries while preserving exact character
offsets and section paths so citations can point to precise source locations.
"""
from __future__ import annotations

from langchain_core.runnables import RunnableConfig

from ..logging_config import get_logger
from ..retrieval.chunking import chunk_document
from ..state.models import GraphState
from .common import make_trace, now
from .runtime import get_settings_from

log = get_logger("node.chunk_documents")


def chunk_documents(state: GraphState, config: RunnableConfig) -> dict:
    started = now()
    settings = get_settings_from(config)

    # Prebuilt corpus already provides chunks.
    if state.use_prebuilt_index and state.chunks:
        log.info("chunk_documents.prebuilt", name=state.prebuilt_index_name)
        return {
            "trace": [
                make_trace(
                    "chunk_documents",
                    started,
                    detail=f"using prebuilt chunks from {state.prebuilt_index_name}",
                )
            ],
        }

    chunks = []
    for doc in state.documents:
        chunks.extend(chunk_document(doc, max_chars=settings.chunk_max_chars))
    log.info("chunk_documents.ok", chunks=len(chunks))
    return {
        "chunks": chunks,
        "trace": [
            make_trace("chunk_documents", started,
                       detail=f"{len(chunks)} chunks from {len(state.documents)} docs")
        ],
    }
