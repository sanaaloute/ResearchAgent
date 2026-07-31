"""Deterministic citation verification — pure code, no LLM involved.

Rule (per spec): after whitespace normalization, ``excerpt`` must be an exact
contiguous substring of the cited source document.  Location (section path)
is verified against the chunks that actually contain the excerpt.
"""
from __future__ import annotations

from ..state.models import Chunk, Citation, Claim, Document
from ..textutil import normalize_ws


class CitationVerifier:
    def __init__(self, documents: list[Document], chunks: list[Chunk]) -> None:
        self._docs_by_source = {d.source_id: d for d in documents}
        # normalized full text per source
        self._norm_text = {
            d.source_id: normalize_ws(d.normalized_text) for d in documents
        }
        # chunks per source, shortest first (most precise location first)
        self._chunks_by_source: dict[str, list[Chunk]] = {}
        for chunk in chunks:
            self._chunks_by_source.setdefault(chunk.source_id, []).append(chunk)
        for source_chunks in self._chunks_by_source.values():
            source_chunks.sort(key=lambda c: len(c.text))

    # -- primitive checks -----------------------------------------------------
    def excerpt_exists(self, source_id: str, excerpt: str) -> bool:
        text = self._norm_text.get(source_id)
        if text is None:
            return False
        return normalize_ws(excerpt) in text

    def locate(self, source_id: str, excerpt: str) -> str | None:
        """Heading path of the most precise chunk containing the excerpt."""
        needle = normalize_ws(excerpt)
        for chunk in self._chunks_by_source.get(source_id, []):
            if needle in normalize_ws(chunk.text):
                return chunk.heading_path
        return None

    # -- citation-level -------------------------------------------------------
    def verify_citation(self, citation: Citation) -> tuple[Citation, list[str]]:
        """Return (updated citation, issues). Never raises."""
        issues: list[str] = []
        updated = citation.model_copy(deep=True)

        doc = self._docs_by_source.get(citation.source_id)
        if doc is None:
            updated.verified = False
            issues.append(
                f"citation references unknown source_id {citation.source_id!r}"
            )
            return updated, issues
        if citation.file != doc.file:
            issues.append(
                f"citation file {citation.file!r} does not match "
                f"{citation.source_id} file {doc.file!r}"
            )
        if not citation.excerpt.strip():
            updated.verified = False
            issues.append("citation excerpt is empty")
            return updated, issues
        if not self.excerpt_exists(citation.source_id, citation.excerpt):
            updated.verified = False
            issues.append(
                f"excerpt is NOT an exact substring of {citation.source_id}: "
                f"{citation.excerpt[:80]!r}..."
            )
            return updated, issues

        located = self.locate(citation.source_id, citation.excerpt)
        if located is None:
            # excerpt exists in full text but not within a single chunk —
            # it spans a chunk boundary; still authentic.
            updated.verified = True
        else:
            updated.verified = True
            if citation.location and citation.location != located:
                issues.append(
                    f"citation location {citation.location!r} corrected to "
                    f"actual section {located!r}"
                )
            updated.location = located
        return updated, issues

    # -- claim-level ----------------------------------------------------------
    def verify_claims(
        self, claims: list[Claim]
    ) -> tuple[list[Claim], list[str]]:
        verified_claims: list[Claim] = []
        all_issues: list[str] = []
        for claim in claims:
            updated = claim.model_copy(deep=True)
            new_citations: list[Citation] = []
            for citation in claim.citations:
                fixed, issues = self.verify_citation(citation)
                new_citations.append(fixed)
                all_issues.extend(f"[{claim.claim_id}] {i}" for i in issues)
            updated.citations = new_citations
            verified_claims.append(updated)
        return verified_claims, all_issues
