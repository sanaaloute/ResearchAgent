"""Agent node: Quality Assurance Agent — verify_report.

Tools: Deterministic Citation Verifier (authoritative) + Quality Reviewer (LLM-backed).
Quality gate with a hard limit of ONE automatic revision. Routing is decided
here via ``Command``:

  * pass                          -> human_review
  * fail, no revision yet         -> draft_report (revision_count = 1)
  * fail, revision already used   -> finalize with status=failed

There is no path that loops without bound: revision_count is monotonic.
"""
from __future__ import annotations

from langchain_core.runnables import RunnableConfig
from langgraph.types import Command
from pydantic import BaseModel, Field

from .. import prompts
from ..llm import LLMError
from ..logging_config import get_logger
from ..state.models import GraphState
from ..verification.citations import CitationVerifier
from ..verification.report_checks import check_report
from .common import make_trace, now
from .runtime import get_llm

log = get_logger("node.verify_report")


class _QualityOutput(BaseModel):
    passed: bool
    issues: list[str] = Field(default_factory=list)


def verify_report(state: GraphState, config: RunnableConfig) -> Command:
    started = now()
    llm = get_llm(config)

    # 1. Re-verify every citation in the draft deterministically.
    verifier = CitationVerifier(state.documents, state.chunks)
    verified_claims, citation_issues = verifier.verify_claims(state.report_claims)

    # 2. Deterministic structural checks (authoritative).
    issues = check_report(verified_claims, state.report_markdown)
    issues.extend(citation_issues)

    # 3. LLM semantic review (advisory, appended to the issue list).
    if not issues:
        # Reviewer sees each claim WITH its citations inline so it can judge
        # support directly (no indirect evidence-id mapping to misread).
        claims_block = "\n".join(
            f"- ({c.type.value}) {c.statement}\n"
            + ("\n".join(
                f"    citation: {cit.source_id} | {cit.location} | "
                f"{cit.excerpt}" for cit in c.citations)
               if c.citations else "    (no citations)")
            for c in verified_claims
        )
        try:
            quality = llm.invoke_json(
                prompts.QUALITY_SYSTEM,
                prompts.QUALITY_USER.format(
                    question=state.question,
                    evidence_block="(verified citations are inlined under each claim)",
                    claims_block=claims_block,
                    markdown=state.report_markdown,
                ),
                _QualityOutput,
            )
            if not quality.passed:
                issues.extend(f"[llm-review] {i}" for i in quality.issues)
        except LLMError as exc:
            # Reviewer unavailable: deterministic checks already passed, so do
            # not fail the draft — disclose the skipped review instead.
            log.error("verify_report.reviewer_unavailable", error=str(exc))
            issues_note = f"LLM quality review unavailable: {exc}"
            trace = make_trace("verify_report", started, detail=issues_note)
            return Command(
                update={
                    "report_claims": verified_claims,
                    "limitations": [issues_note],
                    "trace": [trace],
                },
                goto="human_review",
            )

    if not issues:
        log.info("verify_report.passed")
        return Command(
            update={
                "report_claims": verified_claims,
                "quality_issues": [],
                "trace": [make_trace("verify_report", started, detail="passed")],
            },
            goto="human_review",
        )

    if state.revision_count < 1:
        log.warning("verify_report.failed_revising", issues=len(issues))
        return Command(
            update={
                "report_claims": verified_claims,
                "quality_issues": issues,
                "revision_count": state.revision_count + 1,
                "trace": [
                    make_trace("verify_report", started,
                               detail=f"failed ({len(issues)} issues); auto-revising once")
                ],
            },
            goto="draft_report",
        )

    log.error("verify_report.failed_terminal", issues=len(issues))
    return Command(
        update={
            "report_claims": verified_claims,
            "quality_issues": issues,
            "status": "failed",
            "error": "quality verification failed after the single allowed "
            f"revision: {'; '.join(issues[:5])}",
            "trace": [
                make_trace("verify_report", started, "error",
                           error="quality gate failed after max 1 revision")
            ],
        },
        goto="finalize",
    )
