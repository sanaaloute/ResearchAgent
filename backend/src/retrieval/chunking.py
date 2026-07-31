"""Heading-aware Markdown chunking.

Chunks are split on ATX headings and oversized sections are subdivided on
paragraph boundaries.  Every chunk carries exact [start, end) offsets into the
document's *normalized* text, which is what makes deterministic citation
verification (substring + section location) possible later.
"""
from __future__ import annotations

import re

from ..state.models import Chunk, Document, SectionSpan
from ..textutil import normalize_ws

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


def split_sections(normalized_text: str) -> list[SectionSpan]:
    """Compute heading-delimited spans over normalized text.

    Offsets refer to ``normalized_text`` (whitespace-collapsed).  Since
    normalization changes offsets, we rebuild a synthetic normalized document
    line-by-line and track positions as we go.
    """
    lines = normalized_text.split("\n")
    # normalized_text was produced by collapsing whitespace per line (see
    # loader); re-derive per-line normalized content and offsets.
    spans: list[SectionSpan] = []
    pos = 0
    current_heading = "(document head)"
    current_start = 0
    stack: list[tuple[int, str]] = []

    def line_norm(line: str) -> str:
        return normalize_ws(line)

    for line in lines:
        norm = line_norm(line)
        m = _HEADING.match(norm)
        if m:
            if pos > current_start:
                spans.append(
                    SectionSpan(heading_path=current_heading, start=current_start, end=pos)
                )
            level = len(m.group(1))
            title = m.group(2).strip()
            stack = [(lvl, t) for lvl, t in stack if lvl < level]
            stack.append((level, title))
            current_heading = " > ".join(t for _, t in stack)
            current_start = pos
        pos += len(norm) + 1  # +1 for the newline separator

    if pos > current_start:
        spans.append(
            SectionSpan(heading_path=current_heading, start=current_start, end=pos)
        )
    return spans


def chunk_document(doc: Document, max_chars: int = 1400) -> list[Chunk]:
    """Split one document into chunks aligned to its section spans."""
    text = doc.normalized_text
    chunks: list[Chunk] = []
    idx = 0
    for span in doc.sections or split_sections(text):
        seg = text[span.start : span.end]
        if len(seg) <= max_chars:
            pieces = [(span.start, span.end)]
        else:
            # subdivide on double-newline (paragraph) boundaries, packing
            # paragraphs up to max_chars
            pieces = []
            cur_start = span.start
            cursor = span.start
            for para in re.split(r"\n\s*\n", seg):
                para_len = len(normalize_ws(para)) + 2
                if cursor + para_len - cur_start > max_chars and cursor > cur_start:
                    pieces.append((cur_start, cursor))
                    cur_start = cursor
                cursor += para_len
            pieces.append((cur_start, span.end))
        for start, end in pieces:
            body = text[start:end].strip()
            if not body:
                continue
            idx += 1
            chunks.append(
                Chunk(
                    chunk_id=f"{doc.source_id}#{idx}",
                    source_id=doc.source_id,
                    file=doc.file,
                    heading_path=span.heading_path,
                    text=body,
                    start=start,
                    end=end,
                )
            )
    return chunks
