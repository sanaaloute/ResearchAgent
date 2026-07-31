"""Agent node: Report Writing Agent — draft_report.

Tools: Report Writer (LLM-backed) + Citation Materializer + Verified Evidence Pool.
Composes the final answer from a numbered pool of verified citations. The
writer selects evidence ids; the Citation Materializer turns those ids into
verbatim excerpts, so the writer cannot fabricate citations. Automatic quality
feedback and human rejection feedback are both injected here.
"""
from __future__ import annotations

import json
from collections.abc import Callable

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field, ValidationError

from .. import prompts
from ..llm import LLMError, extract_json
from ..logging_config import get_logger
from ..reporting.markdown import compose_body
from ..state.models import Claim, ClaimType, GraphState
from .common import CitationPool, citation_from_chunk, make_trace, now
from .runtime import get_event_sink, get_llm

log = get_logger("node.draft_report")


class _DraftClaim(BaseModel):
    type: ClaimType = ClaimType.INSUFFICIENT
    statement: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class _DraftOutput(BaseModel):
    claims: list[_DraftClaim] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    summary: str = ""   # narrative synthesis; the full report is code-assembled


def _revision_instructions(state: GraphState) -> str:
    parts: list[str] = []
    if state.human_feedback and state.human_feedback.action == "reject":
        parts.append(
            "The human reviewer REJECTED the previous draft with this feedback "
            f"(address it fully):\n{state.human_feedback.feedback}"
        )
    if state.quality_issues:
        issues = "\n".join(f"- {i}" for i in state.quality_issues)
        parts.append(
            "The previous draft FAILED quality verification. Fix every issue:"
            f"\n{issues}"
        )
    if state.citation_issues:
        issues = "\n".join(f"- {i}" for i in state.citation_issues[:20])
        parts.append(
            "Deterministic citation verification reported (do not reuse any "
            f"unverified excerpt):\n{issues}"
        )
    return "\n\n".join(parts) if parts else "(this is the first draft)"


def _claims_block(state: GraphState) -> str:
    lines = []
    for claim in state.merged_claims:
        verified = sum(1 for c in claim.citations if c.verified)
        lines.append(
            f"- ({claim.type.value}, {verified}/{len(claim.citations)} citations "
            f"verified) {claim.statement}"
        )
    return "\n".join(lines) or "(no analyst claims)"


def _draft_via_stream(
    llm, system: str, user: str, on_event: Callable[[dict], None]
) -> "_DraftOutput":
    """Stream the writer call, emitting ``report_token`` events as text arrives.

    Same JSON contract and retry budget as ``llm.invoke_json(..., retries=2)``:
    the accumulated text is parsed/validated exactly like a non-streamed
    completion.  Note a parse retry re-streams (and re-emits) the tokens —
    acceptable for a progress display.
    """
    last_error: Exception | None = None
    feedback = ""
    for attempt in range(3):  # mirrors invoke_json(retries=2)
        parts: list[str] = []
        try:
            for token in llm.stream(system, user + feedback):
                parts.append(token)
                on_event({"type": "report_token", "ts": now(), "text": token})
            payload = json.loads(extract_json("".join(parts)))
            return _DraftOutput.model_validate(payload)
        except (LLMError, json.JSONDecodeError, ValidationError) as exc:
            last_error = exc
            log.warning(
                "draft_report.stream_retry", attempt=attempt + 1, error=str(exc)[:300]
            )
            feedback = (
                "\n\nYour previous reply was invalid. Error: "
                f"{str(exc)[:500]}\nReply again with ONLY the corrected "
                "JSON value, no prose, no markdown fences."
            )
    raise LLMError(
        f"Model did not produce valid _DraftOutput after 3 attempts: {last_error}"
    )


def draft_report(state: GraphState, config: RunnableConfig) -> dict:
    started = now()
    llm = get_llm(config)

    verified_citations = [
        c for claim in state.merged_claims for c in claim.citations if c.verified
    ]
    # Enrich the pool with every snippet any branch retrieved: chunk text is
    # verbatim source content, so citations materialized from it are authentic
    # by construction (verify_report re-verifies them deterministically).
    covered = {(c.source_id, c.excerpt) for c in verified_citations}
    by_id = {c.chunk_id: c for c in state.chunks}
    extra = []
    for result in state.branch_results:
        for chunk_id in result.evidence_chunk_ids:
            chunk = by_id.get(chunk_id)
            if chunk is None:
                continue
            citation = citation_from_chunk(chunk)
            if (citation.source_id, citation.excerpt) not in covered:
                covered.add((citation.source_id, citation.excerpt))
                extra.append(citation)
    pool = CitationPool([*verified_citations, *extra])
    user_prompt = prompts.DRAFT_USER.format(
        question=state.question,
        evidence_block=pool.render() or "(no verified evidence available)",
        claims_block=_claims_block(state),
        revision_instructions=_revision_instructions(state),
    )
    on_event = get_event_sink(config)
    try:
        if on_event is not None:
            # Run-level event sink present: stream tokens for live progress.
            output = _draft_via_stream(llm, prompts.DRAFT_SYSTEM, user_prompt, on_event)
        else:
            output = llm.invoke_json(
                prompts.DRAFT_SYSTEM,
                user_prompt,
                _DraftOutput,
                retries=2,
            )
    except LLMError as exc:
        log.error("draft_report.failed", error=str(exc))
        return {
            "error": f"draft_report: {exc}",
            "status": "failed",
            "trace": [make_trace("draft_report", started, "error", error=str(exc))],
        }

    claims: list[Claim] = []
    for i, spec in enumerate(output.claims, start=1):
        if not spec.statement.strip():
            continue
        claims.append(
            Claim(
                claim_id=f"R{i}",
                type=spec.type,
                statement=spec.statement,
                citations=pool.resolve(spec.evidence_ids),
                task_id="",
            )
        )
    if not claims:
        claims.append(
            Claim(
                claim_id="R1",
                type=ClaimType.INSUFFICIENT,
                statement="现有资料不足以形成任何有证据支持的结论。",
                citations=[],
            )
        )
    log.info("draft_report.ok", claims=len(claims), limitations=len(output.limitations))
    return {
        "report_claims": claims,
        "report_markdown": compose_body(state.question, output.summary, claims),
        "limitations": output.limitations,
        "trace": [
            make_trace("draft_report", started,
                       detail=f"{len(claims)} claims, pool={len(pool)} verified citations")
        ],
    }
