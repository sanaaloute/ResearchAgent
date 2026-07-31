"""Chunking & RRF tests."""
from __future__ import annotations

from src.documents import load_documents
from src.retrieval.chunking import chunk_document
from src.retrieval.rrf import reciprocal_rank_fusion
from src.state.models import Chunk
from src.textutil import normalize_ws


def test_chunks_cover_document(docs_dir):
    docs, _ = load_documents([str(docs_dir)])
    doc = next(d for d in docs if d.source_id == "DOC-A")
    chunks = chunk_document(doc)
    assert len(chunks) >= 3
    for chunk in chunks:
        # every chunk's text is verbatim content of the normalized document
        assert normalize_ws(chunk.text) in normalize_ws(doc.normalized_text)
        assert chunk.chunk_id.startswith("DOC-A#")
    paths = {c.heading_path for c in chunks}
    assert any(p.endswith("1. Availability") for p in paths)
    assert any(p.endswith("2. Identity") for p in paths)


def _chunk(cid: str) -> Chunk:
    return Chunk(chunk_id=cid, source_id="S", file="f", heading_path="h",
                 text="t", start=0, end=1)


def test_rrf_prefers_consensus():
    bm25 = [_chunk("a"), _chunk("b"), _chunk("c")]
    vec = [_chunk("b"), _chunk("a"), _chunk("d")]
    fused = reciprocal_rank_fusion([bm25, vec], k=60)
    order = [c.chunk_id for c, _ in fused]
    # b ranks 2nd+1st -> fused score beats a (1st+2nd)? no: a=1/61+1/62, b=1/62+1/61
    assert set(order[:2]) == {"a", "b"}
    assert order.index("b") <= 1
    assert order[-1] in {"c", "d"}


def test_rrf_score_math():
    fused = reciprocal_rank_fusion([[_chunk("x")]], k=60)
    assert abs(fused[0][1] - 1 / 61) < 1e-12
