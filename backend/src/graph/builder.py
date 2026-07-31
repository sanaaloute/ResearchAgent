"""Graph assembly.

    load_documents --(error)--> finalize
                   --(use_internet)--> internet_search --> chunk_documents
                   --(default)-------> chunk_documents -> build_index -> planner
      --Send--> research (x N, parallel) --> merge_evidence
      -> detect_conflicts -> verify_citations -> draft_report
      -> verify_report --(fail, 1st)--> draft_report   (single auto revision)
                     --(fail, 2nd)--> finalize (status=failed)
                     --(pass)-------> human_review --interrupt()-->
                        approve -> finalize
                        reject  -> draft_report (draft+verify only)

The same compiled graph handles fresh runs and resumes; state is checkpointed
after every super-step via the configured persistent checkpointer.
"""
from __future__ import annotations

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from ..nodes.build_index import build_index
from ..nodes.chunk_documents import chunk_documents
from ..nodes.detect_conflicts import detect_conflicts
from ..nodes.draft_report import draft_report
from ..nodes.finalize import finalize
from ..nodes.human_review import human_review
from ..nodes.internet_search import internet_search
from ..nodes.load_documents import load_documents
from ..nodes.merge_evidence import merge_evidence
from ..nodes.planner import planner
from ..nodes.research import research
from ..nodes.verify_citations import verify_citations
from ..nodes.verify_report import verify_report
from ..state.models import GraphState, ResearchInput
from .routing import fan_out_research, route_after_draft, route_after_load


def build_graph(checkpointer: BaseCheckpointSaver | None = None):
    builder = StateGraph(GraphState)

    builder.add_node("load_documents", load_documents)
    builder.add_node("internet_search", internet_search)
    builder.add_node("chunk_documents", chunk_documents)
    builder.add_node("build_index", build_index)
    builder.add_node("planner", planner)
    builder.add_node("research", research, input_schema=ResearchInput)
    builder.add_node("merge_evidence", merge_evidence)
    builder.add_node("detect_conflicts", detect_conflicts)
    builder.add_node("verify_citations", verify_citations)
    builder.add_node("draft_report", draft_report)
    builder.add_node("verify_report", verify_report)
    builder.add_node("human_review", human_review)
    builder.add_node("finalize", finalize)

    builder.add_edge(START, "load_documents")
    builder.add_conditional_edges("load_documents", route_after_load,
                                  ["internet_search", "chunk_documents", "finalize"])
    builder.add_edge("internet_search", "chunk_documents")
    builder.add_edge("chunk_documents", "build_index")
    builder.add_edge("build_index", "planner")
    # dynamic parallel fan-out / fan-in
    builder.add_conditional_edges("planner", fan_out_research, ["research"])
    builder.add_edge("research", "merge_evidence")
    builder.add_edge("merge_evidence", "detect_conflicts")
    builder.add_edge("detect_conflicts", "verify_citations")
    builder.add_edge("verify_citations", "draft_report")
    builder.add_conditional_edges("draft_report", route_after_draft,
                                  ["verify_report", "finalize"])
    # verify_report and human_review route themselves via Command(goto=...)
    builder.add_edge("finalize", END)

    return builder.compile(checkpointer=checkpointer)
