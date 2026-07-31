"""Agent node: Finalization Agent — finalize.

Tools: Report Renderer + Export Writer.
Settles the final status (completed / partial / failed) and exports all
artifacts: report.md, report.json, and run_trace.json.
"""
from __future__ import annotations

from langchain_core.runnables import RunnableConfig

from ..config import relative_path
from ..logging_config import get_logger
from ..reporting.export import export_outputs
from ..reporting.markdown import render_report
from ..state.models import GraphState
from .common import make_trace, now
from .runtime import get_settings_from

log = get_logger("node.finalize")


def _paths_detail(paths: dict[str, str]) -> str:
    return "; ".join(f"{k}={relative_path(v)}" for k, v in paths.items())


def finalize(state: GraphState, config: RunnableConfig) -> dict:
    started = now()
    settings = get_settings_from(config)

    if state.error:
        status = "failed"
    elif state.human_feedback and state.human_feedback.action == "approve":
        failed_branches = any(r.status == "failed" for r in state.branch_results)
        status = "partial" if (state.failed_sources or failed_branches) else "completed"
    else:
        status = "failed" if not state.report_markdown else state.status

    final_state = state.model_copy(update={"status": status})
    report_md = render_report(final_state)
    try:
        paths = export_outputs(settings.abs_output_dir(), final_state, report_md)
        detail = _paths_detail(paths)
        log.info("finalize.exported", **paths)
    except OSError as exc:
        log.error("finalize.export_failed", error=str(exc))
        detail = f"export failed: {exc}"
        return {
            "status": status,
            "report_markdown": report_md,
            "error": f"finalize: artifact export failed: {exc}",
            "trace": [make_trace("finalize", started, "error", error=detail)],
        }

    return {
        "status": status,
        "report_markdown": report_md,
        "trace": [make_trace("finalize", started, detail=f"status={status}; {detail}")],
    }
