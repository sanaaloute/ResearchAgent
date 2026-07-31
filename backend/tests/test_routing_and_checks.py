"""Routing functions and the deterministic quality gate."""
from __future__ import annotations

from langgraph.types import Send

from src.graph.routing import fan_out_research, route_after_draft, route_after_load
from src.state.models import (
    Citation,
    Claim,
    ClaimType,
    GraphState,
    SubTask,
)
from src.verification.report_checks import check_report


def test_fan_out_one_send_per_subtask():
    state = GraphState(
        question="q",
        subtasks=[SubTask(task_id="T1", question="a"),
                  SubTask(task_id="T2", question="b"),
                  SubTask(task_id="T3", question="c")],
    )
    sends = fan_out_research(state)
    assert len(sends) == 3
    assert all(isinstance(s, Send) and s.node == "research" for s in sends)
    assert [s.arg.subtask.task_id for s in sends] == ["T1", "T2", "T3"]


def test_route_after_load():
    assert route_after_load(GraphState(error="boom")) == "finalize"
    assert route_after_load(GraphState()) == "chunk_documents"


def test_route_after_draft():
    assert route_after_draft(GraphState(error="boom")) == "finalize"
    assert route_after_draft(GraphState()) == "verify_report"


def _verified_claim(**kw) -> Claim:
    data = dict(
        claim_id="R1",
        type=ClaimType.FACT,
        statement="s",
        citations=[
            Citation(source_id="S", file="f", location="l", excerpt="e", verified=True)
        ],
    )
    data.update(kw)
    return Claim(**data)


def test_check_report_happy_path():
    assert check_report([_verified_claim()], "## body") == []


def test_check_report_flags_unverified():
    claim = _verified_claim()
    claim.citations[0].verified = False
    issues = check_report([claim], "## body")
    assert any("failed deterministic verification" in i for i in issues)


def test_check_report_fact_without_citations():
    claim = _verified_claim(citations=[])
    issues = check_report([claim], "## body")
    assert any("no citations" in i for i in issues)


def test_check_report_insufficient_needs_no_citations():
    claim = _verified_claim(type=ClaimType.INSUFFICIENT, citations=[])
    assert check_report([claim], "## body") == []


def test_check_report_empty_markdown():
    assert any("empty" in i for i in check_report([_verified_claim()], "  "))
