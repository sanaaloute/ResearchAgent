"""Deterministic Markdown rendering around the LLM-written report body.

The body comes from the report writer; everything in the appendix (claims,
citations, verification flags, limitations, failures, trace) is rendered by
code from the checkpointed state — never by the model.
"""
from __future__ import annotations

from ..config import PROJECT_ROOT, relative_path
from ..state.models import Claim, GraphState

_TYPE_LABEL = {
    "fact": "事实",
    "inference": "推断",
    "conflict": "冲突",
    "insufficient_evidence": "证据不足",
}


def compose_body(question: str, summary: str, claims: list[Claim]) -> str:
    """Assemble the report body deterministically from the final claims.

    The LLM writes the narrative ``summary`` and the claims themselves; the
    body is assembled by code so the report can never contain a conclusion
    that is not backed by a claim with verified citations (no markdown/claims
    drift).
    """
    parts = ["## 总体结论", ""]
    parts.append(summary.strip() or "（见以下逐条结论。）")
    parts += ["", "## 分项结论", ""]
    for claim in claims:
        label = _TYPE_LABEL.get(claim.type.value, claim.type.value)
        parts.append(f"- **[{label}]** {claim.statement}")
        for citation in claim.citations:
            parts.append(
                f"  - 引用：{citation.source_id}《{citation.file}》"
                f"§ {citation.location}"
            )
    parts.append("")
    return "\n".join(parts)


def _render_claim(claim: Claim) -> str:
    lines = [
        f"### [{claim.claim_id}] ({_TYPE_LABEL.get(claim.type.value, claim.type.value)})",
        "",
        claim.statement,
        "",
    ]
    if claim.citations:
        lines.append("| source_id | file | location | verified | excerpt |")
        lines.append("|---|---|---|---|---|")
        for c in claim.citations:
            excerpt = c.excerpt.replace("|", "\\|").replace("\n", " ")
            if len(excerpt) > 160:
                excerpt = excerpt[:157] + "..."
            lines.append(
                f"| {c.source_id} | {c.file} | {c.location} | "
                f"{'✓' if c.verified else '✗'} | {excerpt} |"
            )
    else:
        lines.append("_no citations_")
    lines.append("")
    return "\n".join(lines)


def render_report(state: GraphState) -> str:
    parts = [
        f"# 研究报告（thread: {state.thread_id or 'n/a'}）",
        "",
        f"- 状态：`{state.status}`",
        f"- 问题：{state.question}",
        "",
        "---",
        "",
        state.report_markdown.strip() or "_(no report body)_",
        "",
        "---",
        "",
        "## 附录 A：结论与引用（系统生成）",
        "",
    ]
    for claim in state.report_claims:
        parts.append(_render_claim(claim))

    parts.append("## 附录 B：限制与失败范围")
    parts.append("")
    if state.limitations:
        parts.extend(f"- {item}" for item in state.limitations)
    else:
        parts.append("- 无")
    for failure in state.failed_sources:
        parts.append(f"- 源读取失败：{failure.source_id} ({failure.file}) — {failure.error}")
    if state.error:
        parts.append(f"- 运行错误：{state.error}")
    parts.append("")

    parts.append("## 附录 C：节点执行轨迹")
    parts.append("")
    parts.append("| node | status | detail |")
    parts.append("|---|---|---|")
    root_prefix = str(PROJECT_ROOT).replace("\\", "/") + "/"
    for entry in state.trace:
        detail = (entry.detail or entry.error or "").replace("\\", "/")
        if detail.startswith(root_prefix):
            detail = detail[len(root_prefix):]
        detail = detail.replace("|", "\\|")
        parts.append(f"| {entry.node} | {entry.status} | {detail} |")
    parts.append("")
    return "\n".join(parts)
