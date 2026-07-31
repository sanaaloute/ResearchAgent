"""Deterministic quality gate for the draft report.

These checks run before (and independently of) the LLM quality reviewer;
any failure here is authoritative and drives the single allowed revision.
"""
from __future__ import annotations

from ..state.models import Claim, ClaimType


def check_report(claims: list[Claim], markdown: str) -> list[str]:
    issues: list[str] = []
    if not markdown.strip():
        issues.append("report markdown is empty")
    if not claims:
        issues.append("report contains no claims")
        return issues
    for claim in claims:
        if not claim.statement.strip():
            issues.append(f"[{claim.claim_id}] empty statement")
        if claim.type is ClaimType.INSUFFICIENT:
            continue  # citations optional for explicit gaps
        if not claim.citations:
            issues.append(f"[{claim.claim_id}] {claim.type} claim has no citations")
            continue
        unverified = [c for c in claim.citations if not c.verified]
        if unverified:
            issues.append(
                f"[{claim.claim_id}] {len(unverified)} citation(s) failed "
                "deterministic verification"
            )
    return issues
