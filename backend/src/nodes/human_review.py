"""Agent node: Human Review Agent — human_review.

Tool: Human Review Portal (UI/API).
Pauses the graph via ``interrupt()`` until a human approves or rejects the draft.
Resuming with ``Command(resume={"action": ..., "feedback": ...})`` routes:

  * approve -> finalize (status completed/partial decided there)
  * reject  -> draft_report ONLY (per spec demo: no reload, no re-research)
"""
from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.types import Command, interrupt

from ..logging_config import get_logger
from ..state.models import GraphState, HumanFeedback
from .common import make_trace, now

log = get_logger("node.human_review")


def human_review(state: GraphState, config: RunnableConfig) -> Command:
    started = now()
    # Concise interrupt payload: enough for a human to review but not the
    # full citation dump; the resume value carries the actual decision.
    payload = {
        "kind": "human_review",
        "thread_id": state.thread_id,
        "status": state.status,
        "claims_count": len(state.report_claims),
        "claims_summary": [
            {"id": c.claim_id, "type": c.type.value, "statement": c.statement}
            for c in state.report_claims
        ],
        "limitations_count": len(state.limitations),
        "revision_count": state.revision_count,
        "report_excerpt": "\n".join(
            state.report_markdown.splitlines()[:8]
        ) if state.report_markdown else "",
        "instructions": (
            "Resume with: resume --thread-id <tid> --approve | "
            "resume --thread-id <tid> --reject --feedback '<what to change>'"
        ),
    }
    decision = interrupt(payload) or {}
    action = str(decision.get("action", "")).strip().lower()
    feedback = str(decision.get("feedback", "")).strip()

    if action == "approve":
        log.info("human_review.approved")
        return Command(
            update={
                "human_feedback": HumanFeedback(action="approve", feedback=feedback),
                "trace": [make_trace("human_review", started, detail="approved")],
            },
            goto="finalize",
        )

    # reject (default for any non-approve action with feedback)
    log.info("human_review.rejected", feedback=feedback[:120])
    return Command(
        update={
            "human_feedback": HumanFeedback(action="reject", feedback=feedback),
            "human_revision_count": state.human_revision_count + 1,
            # a human-driven revision cycle gets its own single automatic
            # revision budget; the auto-revision limit applies per cycle
            "revision_count": 0,
            "quality_issues": [],
            "trace": [
                make_trace("human_review", started,
                           detail=f"rejected; revising draft only (feedback: {feedback[:80]})")
            ],
        },
        goto="draft_report",
    )
