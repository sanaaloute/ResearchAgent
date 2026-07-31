"""Reciprocal Rank Fusion of multiple ranked result lists (pure function)."""
from __future__ import annotations

from ..state.models import Chunk


def reciprocal_rank_fusion(
    rankings: list[list[Chunk]], k: int = 60, top_k: int | None = None
) -> list[tuple[Chunk, float]]:
    """Fuse ranked lists; each list is ordered best-first.

    score(d) = sum over lists of 1 / (k + rank(d)).  Returns fused,
    score-descending (chunk, score) pairs.
    """
    scores: dict[str, float] = {}
    by_id: dict[str, Chunk] = {}
    for ranking in rankings:
        for rank, chunk in enumerate(ranking, start=1):
            scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1.0 / (k + rank)
            by_id[chunk.chunk_id] = chunk
    fused = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    if top_k is not None:
        fused = fused[:top_k]
    return [(by_id[cid], score) for cid, score in fused]
