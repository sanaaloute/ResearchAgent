"""Agent node: Evidence Integration Agent — detect_conflicts.

Tool: Conflict Analyst (LLM-backed) + Citation Materializer.
Groups conflicting claims by id and explains the disagreement. Citations for
new conflict claims are materialized by code from the referenced claims so no
new excerpt text can be invented here.
"""
from __future__ import annotations

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field

from .. import prompts
from .. import prompts
from ..llm import LLMError
from ..logging_config import get_logger
from ..state.models import Claim, ClaimType, GraphState
from .common import make_trace, now
from .runtime import get_llm

log = get_logger("node.detect_conflicts")


class _ConflictSpec(BaseModel):
    statement: str
    claim_ids: list[str] = Field(default_factory=list)
    resolved: bool = False


class _ConflictOutput(BaseModel):
    conflicts: list[_ConflictSpec] = Field(default_factory=list)


def _claims_block(claims: list[Claim]) -> tuple[str, dict[str, Claim]]:
    label_of: dict[str, Claim] = {}
    lines: list[str] = []
    for i, claim in enumerate(claims, start=1):
        label = f"C{i}"
        label_of[label] = claim
        excerpt_blocks = "\n".join(
            prompts.wrap_untrusted(c.excerpt, c.source_id, c.file)
            for c in claim.citations
        )
        lines.append(
            f"[{label}] ({claim.type.value}) {claim.statement}\n"
            f"citations ({len(claim.citations)}):\n{excerpt_blocks}"
        )
    return "\n\n".join(lines), label_of


def detect_conflicts(state: GraphState, config: RunnableConfig) -> dict:
    started = now()
    if len(state.merged_claims) < 2:
        return {
            "trace": [make_trace("detect_conflicts", started, detail="skipped (<2 claims)")],
        }
    llm = get_llm(config)
    block, label_of = _claims_block(state.merged_claims)
    try:
        output = llm.invoke_json(
            prompts.CONFLICT_SYSTEM,
            prompts.CONFLICT_USER.format(question=state.question, claims_block=block),
            _ConflictOutput,
        )
    except LLMError as exc:
        log.error("detect_conflicts.degraded", error=str(exc))
        return {
            "limitations": [f"conflict analysis unavailable: {exc}"],
            "trace": [make_trace("detect_conflicts", started, "error", error=str(exc))],
        }

    conflict_claims: list[Claim] = []
    for i, spec in enumerate(output.conflicts, start=1):
        citations = []
        seen: set[tuple[str, str]] = set()
        for label in spec.claim_ids:
            src = label_of.get(label.strip().upper())
            if src is None:
                continue
            for c in src.citations:
                key = (c.source_id, c.excerpt)
                if key not in seen:
                    seen.add(key)
                    citations.append(c.model_copy(deep=True))
        if len(spec.claim_ids) < 2 or not citations:
            continue
        conflict_claims.append(
            Claim(
                claim_id=f"X{i}",
                type=ClaimType.CONFLICT,
                statement=spec.statement,
                citations=citations,
                task_id="",
            )
        )

    merged = [*state.merged_claims, *conflict_claims]
    log.info("detect_conflicts.ok", conflicts=len(conflict_claims))
    return {
        "merged_claims": merged,
        "trace": [
            make_trace("detect_conflicts", started,
                       detail=f"{len(conflict_claims)} conflict claim(s)")
        ],
    }
