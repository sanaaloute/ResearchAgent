"""Tests for node-level progress events in ``src.runner._invoke_with_events``.

The events wrapper must report node enter/exit while preserving the exact
interrupt/resume semantics of a plain ``graph.invoke``.
"""
from __future__ import annotations

from langgraph.types import Command

from src.graph.builder import build_graph
from src.runner import _invoke_with_events
from src.state.models import GraphState
from src.storage.checkpointer import open_checkpointer
from tests.conftest import ScriptedLLM

QUESTION = "Does Business include SAML SSO and what availability is offered?"


def _config(settings, llm, thread_id):
    return {"configurable": {"thread_id": thread_id, "settings": settings, "llm": llm}}


def test_node_events_and_interrupt_resume_preserved(test_settings, docs_dir):
    llm = ScriptedLLM()
    events: list[dict] = []
    with open_checkpointer(test_settings) as cp:
        graph = build_graph(cp)
        config = _config(test_settings, llm, "events-1")
        initial = GraphState(
            question=QUESTION,
            documents_input=[str(docs_dir)],
            thread_id="events-1",
        )

        _invoke_with_events(graph, initial, config, events.append)

        # The human_review interrupt still pauses the run exactly like invoke.
        assert graph.get_state(config).next == ("human_review",)

        # Node lifecycle events (report_token progress events may appear too).
        node_events = [e for e in events if "node" in e]
        started = [e["node"] for e in node_events if e["status"] == "started"]
        finished = [e["node"] for e in node_events if e["status"] == "finished"]
        for expected in (
            "load_documents",
            "chunk_documents",
            "build_index",
            "planner",
            "research",
            "draft_report",
        ):
            assert expected in started, f"missing started event for {expected}"
            assert expected in finished, f"missing finished event for {expected}"
        assert all(
            e["ts"] > 0 and e["node"] and e["status"] in ("started", "finished")
            for e in node_events
        )

        # Resume (approve) still works through the same wrapper and completes.
        _invoke_with_events(
            graph, Command(resume={"action": "approve"}), config, events.append
        )
        assert graph.get_state(config).next == ()
        assert "finalize" in [
            e["node"] for e in events if "node" in e and e["status"] == "finished"
        ]


def test_no_callback_behaves_like_plain_invoke(test_settings, docs_dir):
    llm = ScriptedLLM()
    with open_checkpointer(test_settings) as cp:
        graph = build_graph(cp)
        config = _config(test_settings, llm, "events-2")
        initial = GraphState(
            question=QUESTION,
            documents_input=[str(docs_dir)],
            thread_id="events-2",
        )
        _invoke_with_events(graph, initial, config, None)
        assert graph.get_state(config).next == ("human_review",)
