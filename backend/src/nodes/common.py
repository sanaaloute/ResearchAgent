"""Shared helpers for graph nodes: tracing and the evidence pool."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from .. import prompts
from ..state.models import Citation, Chunk, TraceEntry, utcnow

MAX_EXCERPT_CHARS = 1600  # safety cap; chunks are ≤ CHUNK_MAX_CHARS anyway


def make_trace(
    node: str, started: float, status: str = "ok", detail: str = "", error: str | None = None
) -> TraceEntry:
    return TraceEntry(
        node=node,
        started_at=datetime.fromtimestamp(started, tz=timezone.utc),
        ended_at=utcnow(),
        status="error" if status == "error" else "ok",
        detail=detail,
        error=error,
    )


def now() -> float:
    return time.time()


def excerpt_of(text: str, max_chars: int = MAX_EXCERPT_CHARS) -> str:
    """A verbatim excerpt: a prefix cut at a word boundary.

    Any prefix of the source text remains an exact contiguous substring, so
    excerpts built this way are authentic by construction.
    """
    text = text.strip()
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    if " " in cut:
        cut = cut[: cut.rfind(" ")]
    return cut.strip()


def citation_from_chunk(chunk: Chunk) -> Citation:
    return Citation(
        source_id=chunk.source_id,
        file=chunk.file,
        location=chunk.heading_path,
        excerpt=excerpt_of(chunk.text),
        verified=False,
    )


class EvidencePool:
    """Numbered evidence snippets (E1..En) shown to the model.

    The model refers to snippets by id; citations are materialized by code
    from the verbatim snippet text, so the model can never fabricate an
    excerpt — only select from real ones.
    """

    def __init__(self, chunks: list[Chunk]) -> None:
        self._by_id: dict[str, Chunk] = {}
        for i, chunk in enumerate(chunks, start=1):
            self._by_id[f"E{i}"] = chunk

    def render(self) -> str:
        lines = []
        for eid, chunk in self._by_id.items():
            lines.append(
                f"[{eid}] source_id={chunk.source_id} | file={chunk.file} | "
                f"section={chunk.heading_path}\n"
                f"{prompts.wrap_untrusted(chunk.text, chunk.source_id, chunk.file)}"
            )
        return "\n\n".join(lines)

    def resolve(self, evidence_ids: list[str]) -> list[Citation]:
        citations = []
        for eid in evidence_ids:
            chunk = self._by_id.get(eid.strip().upper())
            if chunk is not None:
                citations.append(citation_from_chunk(chunk))
        return citations

    def __len__(self) -> int:
        return len(self._by_id)


class CitationPool:
    """Numbered pool over already-verified citations (for the report writer)."""

    def __init__(self, citations: list[Citation]) -> None:
        self._by_id: dict[str, Citation] = {}
        seen: set[tuple[str, str]] = set()
        i = 0
        for citation in citations:
            key = (citation.source_id, citation.excerpt)
            if key in seen:
                continue
            seen.add(key)
            i += 1
            self._by_id[f"E{i}"] = citation

    def render(self) -> str:
        lines = []
        for eid, c in self._by_id.items():
            lines.append(
                f"[{eid}] source_id={c.source_id} | file={c.file} | "
                f"section={c.location}\n"
                f"{prompts.wrap_untrusted(c.excerpt, c.source_id, c.file)}"
            )
        return "\n\n".join(lines)

    def resolve(self, evidence_ids: list[str]) -> list[Citation]:
        out = []
        for eid in evidence_ids:
            citation = self._by_id.get(eid.strip().upper())
            if citation is not None:
                out.append(citation.model_copy(deep=True))
        return out

    def __len__(self) -> int:
        return len(self._by_id)
