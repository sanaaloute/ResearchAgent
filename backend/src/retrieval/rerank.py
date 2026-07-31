"""Reranking stage.

Primary backend: a real cross-encoder (BAAI/bge-reranker-v2-m3 via
sentence-transformers, optional dependency).  When the backend is disabled or
the dependency is absent we keep the RRF order and say so — the pipeline
never fabricates scores.
"""
from __future__ import annotations

from ..config import Settings
from ..logging_config import get_logger
from ..state.models import Chunk

log = get_logger("retrieval.rerank")


class CrossEncoderReranker:
    def __init__(self, settings: Settings) -> None:
        try:
            from sentence_transformers import CrossEncoder
        except ImportError as exc:
            raise RuntimeError(
                "sentence-transformers is not installed; "
                "pip install -r requirements-optional.txt"
            ) from exc
        self.model = CrossEncoder(settings.reranker_model)

    def rerank(
        self, query: str, candidates: list[Chunk], top_k: int
    ) -> list[Chunk]:
        if not candidates:
            return []
        pairs = [(query, c.text) for c in candidates]
        scores = self.model.predict(pairs)
        order = sorted(
            zip(candidates, scores), key=lambda item: float(item[1]), reverse=True
        )
        return [c for c, _ in order[:top_k]]


class RRFOrderReranker:
    """Fallback: keep RRF order (explicit no-op, logged once)."""

    def __init__(self) -> None:
        log.warning("reranker.disabled", detail="keeping RRF fusion order")

    def rerank(self, query: str, candidates: list[Chunk], top_k: int) -> list[Chunk]:
        return candidates[:top_k]


def build_reranker(settings: Settings):
    if settings.reranker_backend == "cross_encoder":
        try:
            return CrossEncoderReranker(settings)
        except Exception as exc:  # noqa: BLE001 - degrade with a clear log
            log.error("reranker.unavailable", error=str(exc))
    return RRFOrderReranker()
