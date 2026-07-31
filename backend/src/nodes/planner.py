"""Agent node: Planning Agent — planner.

Tool: LLM-based task decomposition.
Decomposes the user's research question into a dynamic list of focused,
non-overlapping subtasks that can be investigated in parallel.
"""
from __future__ import annotations

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel

from .. import prompts
from ..llm import LLMError
from ..logging_config import get_logger
from ..state.models import GraphState, SubTask
from .common import make_trace, now
from .runtime import get_llm, get_settings_from

log = get_logger("node.planner")


class _SubTaskSpec(BaseModel):
    question: str
    rationale: str = ""


class _PlannerOutput(BaseModel):
    subtasks: list[_SubTaskSpec]


def _catalog(state: GraphState) -> str:
    lines = []
    for d in state.documents:
        dates = f"published={d.published_date or 'n/a'} effective={d.effective_date or 'n/a'}"
        lines.append(
            f"- {d.source_id} — {d.file} — {d.doc_kind_raw or d.doc_kind.value} ({dates})"
        )
    return "\n".join(lines)


def planner(state: GraphState, config: RunnableConfig) -> dict:
    started = now()
    settings = get_settings_from(config)
    llm = get_llm(config)
    updates: dict = {}
    try:
        output = llm.invoke_json(
            prompts.PLANNER_SYSTEM.format(
                min_tasks=settings.min_subtasks, max_tasks=settings.max_subtasks
            ),
            prompts.PLANNER_USER.format(
                question=state.question, document_catalog=_catalog(state)
            ),
            _PlannerOutput,
        )
        specs = [s for s in output.subtasks if s.question.strip()]
        specs = specs[: settings.max_subtasks]
        if not specs:
            raise LLMError("planner returned zero subtasks")
        subtasks = [
            SubTask(task_id=f"T{i}", question=s.question, rationale=s.rationale)
            for i, s in enumerate(specs, start=1)
        ]
        updates = {
            "subtasks": subtasks,
            "trace": [
                make_trace("planner", started, detail=f"{len(subtasks)} subtasks")
            ],
        }
        log.info("planner.ok", subtasks=len(subtasks))
    except LLMError as exc:
        # Degrade to a single generic subtask (the question itself) — this is
        # not a canned answer, just a narrower plan, and it is disclosed.
        log.error("planner.degraded", error=str(exc))
        updates = {
            "subtasks": [
                SubTask(
                    task_id="T1",
                    question=state.question,
                    rationale="planner LLM call failed; falling back to the raw question",
                )
            ],
            "limitations": [f"planner degraded to a single subtask: {exc}"],
            "trace": [
                make_trace("planner", started, "error",
                           detail="fallback single subtask", error=str(exc))
            ],
        }
    return updates
