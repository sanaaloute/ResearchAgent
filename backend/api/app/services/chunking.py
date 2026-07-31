"""Workspace heading-aware chunker (self-contained port of src/retrieval/chunking).

Markdown-ish parsed text is first normalized (whitespace collapsed per line),
then split on ATX headings into section spans with exact ``[start, end)``
offsets into the normalized text.  Oversized sections are subdivided on
paragraph boundaries.  Every chunk carries its heading path so citations can
point at precise locations.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import structlog

logger = structlog.get_logger(__name__)

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_WS = re.compile(r"\s+")

DOCUMENT_HEAD = "(document head)"


@dataclass(frozen=True)
class SectionSpan:
    """A heading-delimited span of the normalized text."""

    heading_path: str
    start: int
    end: int


@dataclass(frozen=True)
class ChunkData:
    """One addressable chunk of a document."""

    chunk_uid: str
    document_id: str
    chunk_index: int
    heading_path: str
    text: str
    start: int
    end: int


def normalize_ws(text: str) -> str:
    """Collapse every whitespace run to a single space and strip the ends."""
    return _WS.sub(" ", text).strip()


def normalize_document(raw: str) -> str:
    """Normalize a whole document while preserving line structure."""
    return "\n".join(normalize_ws(line) for line in raw.splitlines())


def split_sections(normalized_text: str) -> list[SectionSpan]:
    """Compute heading-delimited spans over normalized text.

    Offsets refer to ``normalized_text``.  Because normalization changes
    offsets, positions are tracked while walking the normalized lines.
    """
    spans: list[SectionSpan] = []
    pos = 0
    current_heading = DOCUMENT_HEAD
    current_start = 0
    stack: list[tuple[int, str]] = []

    for line in normalized_text.split("\n"):
        norm = normalize_ws(line)
        match = _HEADING.match(norm)
        if match:
            if pos > current_start:
                spans.append(
                    SectionSpan(heading_path=current_heading, start=current_start, end=pos)
                )
            level = len(match.group(1))
            title = match.group(2).strip()
            stack = [(lvl, t) for lvl, t in stack if lvl < level]
            stack.append((level, title))
            current_heading = " > ".join(t for _, t in stack)
            current_start = pos
        pos += len(norm) + 1  # +1 for the newline separator

    if pos > current_start:
        spans.append(SectionSpan(heading_path=current_heading, start=current_start, end=pos))
    return spans


def _subdivide(text: str, span: SectionSpan, max_chars: int) -> list[tuple[int, int]]:
    """Split an oversized span on paragraph boundaries, packing paragraphs."""
    segment = text[span.start : span.end]
    pieces: list[tuple[int, int]] = []
    cur_start = span.start
    cursor = span.start
    for paragraph in re.split(r"\n\s*\n", segment):
        para_len = len(normalize_ws(paragraph)) + 2
        if cursor + para_len - cur_start > max_chars and cursor > cur_start:
            pieces.append((cur_start, cursor))
            cur_start = cursor
        cursor += para_len
    pieces.append((cur_start, span.end))
    return pieces


def chunk_markdown(
    document_id: str,
    text: str,
    *,
    max_chars: int = 1400,
) -> list[ChunkData]:
    """Split parsed markdown-ish text into heading-aware chunks.

    The text is normalized first; chunk offsets refer to the normalized form,
    and ``chunk.text == normalized[chunk.start:chunk.end].strip()`` always
    holds, which is what makes deterministic citation verification possible.
    """
    normalized = normalize_document(text)
    chunks: list[ChunkData] = []
    index = 0
    for span in split_sections(normalized):
        segment = normalized[span.start : span.end]
        pieces = (
            [(span.start, span.end)]
            if len(segment) <= max_chars
            else _subdivide(normalized, span, max_chars)
        )
        for start, end in pieces:
            body = normalized[start:end].strip()
            if not body:
                continue
            index += 1
            chunks.append(
                ChunkData(
                    chunk_uid=f"{document_id}#{index}",
                    document_id=document_id,
                    chunk_index=index,
                    heading_path=span.heading_path,
                    text=body,
                    start=start,
                    end=end,
                )
            )
    logger.debug(
        "chunked_document",
        document_id=document_id,
        chunk_count=len(chunks),
        max_chars=max_chars,
    )
    return chunks
