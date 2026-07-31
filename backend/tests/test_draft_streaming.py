"""Streaming draft_report tokens: with a run-level event callback the writer
streams ``report_token`` events while producing the exact same final report
as the non-streaming path.
"""
from __future__ import annotations

import json

from src.graph.builder import build_graph
from src.llm import extract_json
from src.runner import _invoke_with_events
from src.state.models import GraphState
from src.storage.checkpointer import open_checkpointer
from tests.conftest import DEFAULT_SCRIPT, ScriptedLLM

QUESTION = "Does Business include SAML SSO and what availability is offered?"


def _run(settings, docs_dir, thread_id, on_event):
    llm = ScriptedLLM()
    with open_checkpointer(settings) as cp:
        graph = build_graph(cp)
        config = {"configurable": {"thread_id": thread_id, "settings": settings, "llm": llm}}
        initial = GraphState(
            question=QUESTION,
            documents_input=[str(docs_dir)],
            thread_id=thread_id,
        )
        _invoke_with_events(graph, initial, config, on_event)
        state = GraphState.model_validate(dict(graph.get_state(config).values))
        assert graph.get_state(config).next == ("human_review",)
        return state


def test_draft_report_streams_tokens_and_matches_plain_run(test_settings, docs_dir):
    plain = _run(test_settings, docs_dir, "stream-plain", None)

    events: list[dict] = []
    streamed = _run(test_settings, docs_dir, "stream-live", events.append)

    tokens = [e for e in events if e.get("type") == "report_token"]
    assert tokens, "draft_report emitted report_token events"
    assert all(e["ts"] > 0 and isinstance(e["text"], str) for e in tokens)

    # The accumulated token stream is the same JSON payload the writer returns.
    payload = json.loads(extract_json("".join(e["text"] for e in tokens)))
    assert payload["summary"] == DEFAULT_SCRIPT["draft"]["summary"]

    # Final state is identical to the non-streaming path.
    assert streamed.report_markdown == plain.report_markdown
    assert [c.statement for c in streamed.report_claims] == [
        c.statement for c in plain.report_claims
    ]
