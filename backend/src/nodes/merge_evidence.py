"""Agent node: Evidence Integration Agent — merge_evidence.

Tool: claim deduplication reducer.
Joins parallel branch results into one claim set, deduplicating by
(type, normalized statement) and accumulating citations.
"""
from __future__ import annotations

from langchain_core.runnables import RunnableConfig

from ..logging_config import get_logger
from ..state.models import Claim, GraphState
from ..textutil import normalize_ws
from .common import make_trace, now

log = get_logger("node.merge_evidence")


def merge_evidence(state: GraphState, config: RunnableConfig) -> dict:
    started = now()
    merged: list[Claim] = []
    limitations: list[str] = []
    seen: dict[tuple[str, str], Claim] = {}

    for result in state.branch_results:
        if result.status == "failed":
            limitations.append(
                f"branch {result.task_id} failed ({result.error}); "
                f"sub-question unanswered: {result.question[:80]}"
            )
            continue
        for claim in result.claims:
            key = (claim.type.value, normalize_ws(claim.statement).lower())
            existing = seen.get(key)
            if existing is not None:
                have = {(c.source_id, c.excerpt) for c in existing.citations}
                for citation in claim.citations:
                    if (citation.source_id, citation.excerpt) not in have:
                        existing.citations.append(citation)
            else:
                seen[key] = claim
                merged.append(claim)

    failed_count = sum(1 for r in state.branch_results if r.status == "failed")
    log.info("merge_evidence.ok", claims=len(merged), failed_branches=failed_count)
    return {
        "merged_claims": merged,
        "limitations": limitations,
        "trace": [
            make_trace(
                "merge_evidence",
                started,
                detail=f"{len(merged)} merged claims, {failed_count} failed branch(es)",
            )
        ],
    }
