"""Agent node: Document Ingestion Agent — build_index.

Tool: Hybrid Search Engine (BM25 + vector + optional reranker).
Builds a hybrid retrieval index from the chunks and stores it in the
in-process registry (DB clients are not serializable); the checkpointed state
only records that the index is ready.
"""
from __future__ import annotations

from langchain_core.runnables import RunnableConfig

from ..logging_config import get_logger
from ..retrieval.engine import get_registry
from ..state.models import GraphState
from .common import make_trace, now
from .runtime import get_settings_from, get_snapshot_store

log = get_logger("node.build_index")


def build_index(state: GraphState, config: RunnableConfig) -> dict:
    started = now()
    settings = get_settings_from(config)
    namespace = state.index_namespace or state.thread_id or "default"

    if state.use_prebuilt_index:
        # No document embedding here: the index was built during setup and loaded
        # into the registry at run start; ensure it is present.
        index = get_registry().get(namespace)
        if index is None:
            from ..retrieval.engine import build_prebuilt_hybrid_index
            from ..retrieval.prebuilt import load_prebuilt_index

            prebuilt = load_prebuilt_index(state.prebuilt_index_name)
            index = build_prebuilt_hybrid_index(
                prebuilt.chunks, prebuilt.vectors, settings
            )
            get_registry().put(namespace, index)
        log.info(
            "build_index.prebuilt_ok",
            name=state.prebuilt_index_name,
            chunks=len(index.chunks),
        )
        return {
            "index_ready": True,
            "trace": [
                make_trace(
                    "build_index",
                    started,
                    detail=f"prebuilt index {state.prebuilt_index_name}",
                )
            ],
        }

    # Reuse a live registry index (same namespace + chunk count) before
    # re-embedding — repeat runs over an unchanged corpus hit the cache.
    index = get_registry().get_or_rebuild(
        settings, namespace, state.chunks, snapshot_store=get_snapshot_store(config)
    )
    log.info(
        "build_index.ok",
        vector_enabled=index.vector_enabled,
        limitations=len(index.limitations),
    )
    return {
        "index_ready": True,
        "limitations": index.limitations,
        "trace": [
            make_trace(
                "build_index",
                started,
                detail=f"vector={'on' if index.vector_enabled else 'off'}; "
                f"chunks={len(state.chunks)}",
            )
        ],
    }
