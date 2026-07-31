"""Conditional routing functions (pure, unit-testable)."""
from __future__ import annotations

from langgraph.types import Send

from ..state.models import GraphState, ResearchInput


def fan_out_research(state: GraphState) -> list[Send]:
    """Dynamic parallel fan-out: one Send per planner subtask."""
    return [
        Send(
            "research",
            ResearchInput(
                subtask=task,
                question=state.question,
                chunks=state.chunks,
                documents=state.documents,
                thread_id=state.thread_id,
                index_namespace=state.index_namespace,
            ),
        )
        for task in state.subtasks
    ]


def route_after_load(state: GraphState) -> str:
    if state.error:
        return "finalize"
    # Internet research is opt-in; the node itself further checks configuration.
    return "internet_search" if state.use_internet else "chunk_documents"


def route_after_draft(state: GraphState) -> str:
    return "finalize" if state.error else "verify_report"
