"""Agent node: Research Agent — research (one branch per subtask via Send).

Tools: Hybrid Search Engine + Citation Materializer.
Each branch retrieves evidence for its assigned sub-question, then extracts
claims grounded only in the numbered snippets. The Citation Materializer
copies verbatim excerpts for every cited evidence id. All branch failures are
contained and recorded in a BranchResult without affecting sibling branches.
"""
from __future__ import annotations

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field

from .. import prompts
from ..logging_config import get_logger
from ..retrieval.engine import get_registry
from ..state.models import BranchResult, Claim, ClaimType, ResearchInput
from .common import EvidencePool, make_trace, now
from .runtime import get_llm, get_settings_from, get_snapshot_store

log = get_logger("node.research")


class _ClaimSpec(BaseModel):
    # tolerant parsing: malformed entries (missing fields) are dropped later
    # instead of failing the whole branch
    type: ClaimType = ClaimType.INSUFFICIENT
    statement: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class _ResearchOutput(BaseModel):
    claims: list[_ClaimSpec] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


def research(input: ResearchInput, config: RunnableConfig) -> dict:
    started = now()
    settings = get_settings_from(config)
    llm = get_llm(config)
    task = input.subtask
    namespace = input.index_namespace or input.thread_id or "default"
    node_name = f"research[{task.task_id}]"
    try:
        index = get_registry().get_or_rebuild(
            settings, namespace, input.chunks, snapshot_store=get_snapshot_store(config)
        )
        hits = index.search(settings, task.question)
        if not hits:
            raise RuntimeError("retrieval returned no evidence snippets")
        pool = EvidencePool(hits)
        output = llm.invoke_json(
            prompts.RESEARCH_SYSTEM,
            prompts.RESEARCH_USER.format(
                question=input.question,
                subtask=task.question,
                evidence_block=pool.render(),
            ),
            _ResearchOutput,
            retries=2,
        )
        claims: list[Claim] = []
        for i, spec in enumerate(output.claims, start=1):
            if not spec.statement.strip():
                continue
            claims.append(
                Claim(
                    claim_id=f"{task.task_id}-{i}",
                    type=spec.type,
                    statement=spec.statement,
                    citations=pool.resolve(spec.evidence_ids),
                    task_id=task.task_id,
                )
            )
        if not claims:
            claims.append(
                Claim(
                    claim_id=f"{task.task_id}-1",
                    type=ClaimType.INSUFFICIENT,
                    statement=f"未能从检索到的证据中回答子任务：{task.question}",
                    citations=[],
                    task_id=task.task_id,
                )
            )
        log.info("research.ok", task=task.task_id, claims=len(claims))
        return {
            "branch_results": [
                BranchResult(
                    task_id=task.task_id,
                    question=task.question,
                    status="done",
                    claims=claims,
                    limitations=output.limitations,
                    evidence_chunk_ids=[c.chunk_id for c in hits],
                )
            ],
            "limitations": output.limitations,
            "trace": [
                make_trace(node_name, started,
                           detail=f"{len(claims)} claims from {len(hits)} snippets")
            ],
        }
    except Exception as exc:  # noqa: BLE001 - partial failure must be contained
        log.error("research.failed", task=task.task_id, error=str(exc))
        return {
            "branch_results": [
                BranchResult(
                    task_id=task.task_id,
                    question=task.question,
                    status="failed",
                    error=str(exc),
                )
            ],
            "limitations": [
                f"research branch {task.task_id} failed: {exc}; "
                f"its scope ({task.question[:60]}) is missing from the evidence base"
            ],
            "trace": [make_trace(node_name, started, "error", error=str(exc))],
        }
