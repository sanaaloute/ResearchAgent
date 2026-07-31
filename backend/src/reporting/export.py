"""Export run artifacts: report.json (spec schema), report.md, run_trace.json."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import relative_path
from ..state.models import GraphState


def build_result(state: GraphState) -> dict[str, Any]:
    """Structured result per the spec schema (core fields + audit extras)."""
    return {
        "thread_id": state.thread_id,
        "status": state.status,
        "question": state.question,
        "claims": [
            {
                "type": claim.type.value,
                "statement": claim.statement,
                "citations": [
                    {
                        "source_id": c.source_id,
                        "file": c.file,
                        "location": c.location,
                        "excerpt": c.excerpt,
                        "verified": c.verified,
                    }
                    for c in claim.citations
                ],
            }
            for claim in state.report_claims
        ],
        "limitations": state.limitations,
        "execution_trace": [
            {
                "node": t.node,
                "started_at": t.started_at.isoformat(),
                "ended_at": t.ended_at.isoformat() if t.ended_at else None,
                "status": t.status,
                "detail": t.detail,
                "error": t.error,
            }
            for t in state.trace
        ],
        # --- audit extras (additive, core fields above are never removed) ---
        "failed_sources": [f.model_dump(mode="json") for f in state.failed_sources],
        "citation_issues": state.citation_issues,
        "quality_issues": state.quality_issues,
        "revision_count": state.revision_count,
        "human_revision_count": state.human_revision_count,
        "human_feedback": (
            state.human_feedback.model_dump(mode="json") if state.human_feedback else None
        ),
        "error": state.error,
    }


def export_outputs(output_dir: Path, state: GraphState, report_md: str) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    result = build_result(state)

    paths = {
        "report_json": output_dir / "report.json",
        "report_md": output_dir / "report.md",
        "run_trace": output_dir / "run_trace.json",
    }
    paths["report_json"].write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    paths["report_md"].write_text(report_md, encoding="utf-8")
    trace_payload = {
        "thread_id": state.thread_id,
        "status": state.status,
        "nodes_executed": len(state.trace),
        "trace": result["execution_trace"],
    }
    paths["run_trace"].write_text(
        json.dumps(trace_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {k: relative_path(v) for k, v in paths.items()}
