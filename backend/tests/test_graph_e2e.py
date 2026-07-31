"""End-to-end graph tests: interrupt/resume, persistence, partial failure,
limited revision.  Uses the ScriptedLLM test double and a sqlite checkpointer
in a tmp dir (still a *persistent* checkpointer — MemorySaver is never used).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from langgraph.types import Command

from src.graph.builder import build_graph
from src.llm import LLMError
from src.state.models import GraphState
from src.storage.checkpointer import open_checkpointer
from tests.conftest import DEFAULT_SCRIPT, ScriptedLLM

QUESTION = "Does Business include SAML SSO and what availability is offered?"


def _config(settings, llm, thread_id):
    return {"configurable": {"thread_id": thread_id, "settings": settings, "llm": llm}}


def _initial(docs_dir, thread_id):
    return GraphState(
        question=QUESTION, documents_input=[str(docs_dir)], thread_id=thread_id
    )


def _state(graph, config) -> GraphState:
    return GraphState.model_validate(dict(graph.get_state(config).values))


def test_full_run_interrupt_then_approve(test_settings, docs_dir, tmp_path):
    llm = ScriptedLLM()
    with open_checkpointer(test_settings) as cp:
        graph = build_graph(cp)
        config = _config(test_settings, llm, "e2e-approve")
        graph.invoke(_initial(docs_dir, "e2e-approve"), config)

        # paused at human review
        assert graph.get_state(config).next == ("human_review",)
        snap = _state(graph, config)
        assert snap.report_claims, "draft claims exist before review"
        assert all(
            c.verified for claim in snap.report_claims for c in claim.citations
        ), "every citation in the draft passed deterministic verification"

        # human approves
        graph.invoke(Command(resume={"action": "approve"}), config)
        final = _state(graph, config)
        assert final.status == "completed"
        assert graph.get_state(config).next == ()

        out = test_settings.abs_output_dir()
        report = json.loads((out / "report.json").read_text(encoding="utf-8"))
        assert report["status"] == "completed"
        assert report["claims"][0]["citations"][0]["verified"] is True
        assert report["execution_trace"], "trace exported"
        assert (out / "report.md").exists()
        assert (out / "run_trace.json").exists()

    # LLM was really exercised through every stage
    assert "planner" in llm.calls and "research" in llm.calls and "draft" in llm.calls


def test_resume_after_process_restart(test_settings, docs_dir):
    """Interrupt, kill 'process' (close checkpointer), reopen, resume by id."""
    llm1 = ScriptedLLM()
    with open_checkpointer(test_settings) as cp:
        graph = build_graph(cp)
        config = _config(test_settings, llm1, "e2e-restart")
        graph.invoke(_initial(docs_dir, "e2e-restart"), config)
        assert graph.get_state(config).next == ("human_review",)
    # --- simulated process exit: context closed, objects dropped ---

    llm2 = ScriptedLLM()
    with open_checkpointer(test_settings) as cp2:
        graph2 = build_graph(cp2)
        config2 = _config(test_settings, llm2, "e2e-restart")
        snap = graph2.get_state(config2)
        assert snap.next == ("human_review",), "checkpoint survived 'restart'"
        graph2.invoke(Command(resume={"action": "approve"}), config2)
        assert _state(graph2, config2).status == "completed"


def test_reject_revises_only_draft_and_verify(test_settings, docs_dir):
    llm = ScriptedLLM()
    with open_checkpointer(test_settings) as cp:
        graph = build_graph(cp)
        config = _config(test_settings, llm, "e2e-reject")
        graph.invoke(_initial(docs_dir, "e2e-reject"), config)
        research_calls = llm.calls.count("research")
        planner_calls = llm.calls.count("planner")

        graph.invoke(
            Command(resume={"action": "reject",
                            "feedback": "请更明确地区分合同口径与产品口径"}),
            config,
        )
        # paused again at human review after re-drafting
        assert graph.get_state(config).next == ("human_review",)
        assert llm.calls.count("draft") == 2, "draft re-executed"
        assert llm.calls.count("planner") == planner_calls, "planner NOT re-run"
        assert llm.calls.count("research") == research_calls, "research NOT re-run"

        state = _state(graph, config)
        assert state.human_feedback and state.human_feedback.action == "reject"
        assert state.revision_count == 0, "auto-revision budget resets per human cycle"
        graph.invoke(Command(resume={"action": "approve"}), config)
        assert _state(graph, config).status == "completed"


def test_failed_branch_preserved_as_partial(test_settings, docs_dir):
    def research_script(user: str):
        if "<subtask>\nDoes Business include SAML SSO?" in user:
            return LLMError("simulated research tool failure")
        return DEFAULT_SCRIPT["research"]

    llm = ScriptedLLM({"research": research_script})
    with open_checkpointer(test_settings) as cp:
        graph = build_graph(cp)
        config = _config(test_settings, llm, "e2e-partial")
        graph.invoke(_initial(docs_dir, "e2e-partial"), config)
        state = _state(graph, config)
        failed = [r for r in state.branch_results if r.status == "failed"]
        done = [r for r in state.branch_results if r.status == "done"]
        assert len(failed) == 1 and len(done) == 1
        assert any("missing from the evidence base" in l for l in state.limitations)

        graph.invoke(Command(resume={"action": "approve"}), config)
        assert _state(graph, config).status == "partial"


def test_quality_gate_allows_exactly_one_revision(test_settings, docs_dir):
    llm = ScriptedLLM({"quality": {"passed": False, "issues": ["unsupported leap"]}})
    with open_checkpointer(test_settings) as cp:
        graph = build_graph(cp)
        config = _config(test_settings, llm, "e2e-quality")
        graph.invoke(_initial(docs_dir, "e2e-quality"), config)
        state = _state(graph, config)
        assert state.status == "failed"
        assert state.revision_count == 1, "exactly one automatic revision"
        assert llm.calls.count("draft") == 2, "draft attempted twice, then stopped"
        assert state.error and "single allowed revision" in state.error
        assert graph.get_state(config).next == ()


def test_conflict_claims_carry_real_citations(test_settings, docs_dir):
    def research_script(user: str):
        if "<subtask>\nDoes Business include SAML SSO?" in user:
            return {
                "claims": [
                    {"type": "fact",
                     "statement": "DOC-A spec includes SAML SSO in Business.",
                     "evidence_ids": ["E1"]}
                ],
                "limitations": [],
            }
        return DEFAULT_SCRIPT["research"]

    conflict_payload = {
        "conflicts": [
            {
                "statement": "DOC-A says Business includes SAML SSO; DOC-B says it is "
                "not in the base subscription. DOC-B precedence clause resolves it: "
                "SAML SSO is not in the base subscription from 2026-06-01.",
                "claim_ids": ["C1", "C2"],
                "resolved": True,
            }
        ]
    }
    llm = ScriptedLLM({"conflict": conflict_payload, "research": research_script})
    with open_checkpointer(test_settings) as cp:
        graph = build_graph(cp)
        config = _config(test_settings, llm, "e2e-conflict")
        graph.invoke(_initial(docs_dir, "e2e-conflict"), config)
        state = _state(graph, config)
        conflicts = [c for c in state.merged_claims if c.type.value == "conflict"]
        assert len(conflicts) == 1
        assert conflicts[0].citations, "conflict claim cites both sides"
        assert all(c.verified for c in conflicts[0].citations)
