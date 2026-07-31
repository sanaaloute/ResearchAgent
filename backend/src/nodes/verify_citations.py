"""Agent node: Evidence Integration Agent — verify_citations.

Tool: Deterministic Citation Verifier.
Performs exact substring verification of every citation in every merged claim.
No LLM is involved; this is an authoritative, deterministic check.
"""
from __future__ import annotations

from langchain_core.runnables import RunnableConfig

from ..logging_config import get_logger
from ..state.models import GraphState
from ..verification.citations import CitationVerifier
from .common import make_trace, now

log = get_logger("node.verify_citations")


def verify_citations(state: GraphState, config: RunnableConfig) -> dict:
    started = now()
    verifier = CitationVerifier(state.documents, state.chunks)
    verified_claims, issues = verifier.verify_claims(state.merged_claims)

    total = sum(len(c.citations) for c in verified_claims)
    bad = sum(1 for c in verified_claims for cit in c.citations if not cit.verified)
    limitations = []
    if bad:
        limitations.append(
            f"{bad} of {total} citation(s) failed deterministic substring "
            "verification; affected conclusions must be treated as unverified"
        )
    log.info("verify_citations.ok", total=total, failed=bad, issues=len(issues))
    return {
        "merged_claims": verified_claims,
        "citation_issues": issues,
        "limitations": limitations,
        "trace": [
            make_trace("verify_citations", started,
                       detail=f"{total - bad}/{total} citations verified")
        ],
    }
