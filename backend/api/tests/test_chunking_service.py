"""Tests for app.services.chunking: heading-aware chunks with exact offsets."""
from __future__ import annotations

from app.services.chunking import (
    chunk_markdown,
    normalize_document,
    split_sections,
)

SAMPLE = """# Alpha

First paragraph of alpha.

## Beta

Second section body text.

# Gamma

Tail section.
"""


def _assert_offsets_exact(text: str, chunks) -> None:
    normalized = normalize_document(text)
    for chunk in chunks:
        assert normalized[chunk.start : chunk.end].strip() == chunk.text


def test_offsets_are_exact_and_cover_document() -> None:
    chunks = chunk_markdown("doc-1", SAMPLE)
    assert len(chunks) == 3
    _assert_offsets_exact(SAMPLE, chunks)
    # chunks are ordered and non-overlapping
    for prev, nxt in zip(chunks, chunks[1:]):
        assert prev.end <= nxt.start


def test_heading_paths_track_hierarchy() -> None:
    chunks = chunk_markdown("doc-1", SAMPLE)
    paths = [chunk.heading_path for chunk in chunks]
    assert paths[0] == "Alpha"
    assert paths[1] == "Alpha > Beta"
    assert paths[2] == "Gamma"


def test_chunk_uid_format_and_indexing() -> None:
    chunks = chunk_markdown("doc-1", SAMPLE)
    assert [c.chunk_uid for c in chunks] == ["doc-1#1", "doc-1#2", "doc-1#3"]
    assert [c.chunk_index for c in chunks] == [1, 2, 3]
    assert all(c.document_id == "doc-1" for c in chunks)


def test_text_without_headings_uses_document_head() -> None:
    text = "Just some text without any headings.\n\nTwo paragraphs even."
    chunks = chunk_markdown("doc-2", text)
    assert len(chunks) == 1
    assert chunks[0].heading_path == "(document head)"
    _assert_offsets_exact(text, chunks)


def test_oversized_section_splits_on_paragraph_boundaries() -> None:
    paragraphs = [f"Paragraph {i} " + ("word " * 40).strip() for i in range(6)]
    text = "# Big\n\n" + "\n\n".join(paragraphs)
    chunks = chunk_markdown("doc-3", text, max_chars=300)
    assert len(chunks) > 1
    _assert_offsets_exact(text, chunks)
    assert all(c.heading_path == "Big" for c in chunks)
    # no chunk may start mid-paragraph
    normalized = normalize_document(text)
    for chunk in chunks:
        before = normalized[: chunk.start]
        assert before == "" or before.endswith("\n\n") or chunk.start == 0 or "\n" == before[-1]


def test_split_sections_offsets_point_into_normalized_text() -> None:
    spans = split_sections(normalize_document(SAMPLE))
    normalized = normalize_document(SAMPLE)
    assert spans[0].start == 0
    for span in spans:
        assert normalized[span.start : span.end].strip()


def test_whitespace_is_normalized() -> None:
    text = "#  Alpha\n\nText   with    extra    spaces."
    chunks = chunk_markdown("doc-4", text)
    assert chunks[0].heading_path == "Alpha"
    assert "extra spaces" in chunks[0].text
    _assert_offsets_exact(text, chunks)
