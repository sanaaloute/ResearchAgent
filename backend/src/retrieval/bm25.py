"""BM25 lexical retrieval over chunks (rank_bm25)."""
from __future__ import annotations

from rank_bm25 import BM25Okapi

from ..state.models import Chunk
from ..textutil import tokenize


class BM25Index:
    def __init__(self, chunks: list[Chunk]) -> None:
        self.chunks = chunks
        self._tokens = [tokenize(c.text) for c in chunks]
        self._bm25 = BM25Okapi(self._tokens)

    @property
    def tokens(self) -> list[list[str]]:
        return self._tokens

    @classmethod
    def from_tokens(cls, chunks: list[Chunk], tokens: list[list[str]]) -> "BM25Index":
        """Rebuild an index from a persisted tokenized corpus (no re-tokenizing)."""
        index = cls.__new__(cls)
        index.chunks = chunks
        index._tokens = [list(t) for t in tokens]
        index._bm25 = BM25Okapi(index._tokens)
        return index

    def search(self, query: str, top_k: int) -> list[tuple[Chunk, float]]:
        scores = self._bm25.get_scores(tokenize(query))
        ranked = sorted(
            zip(self.chunks, scores), key=lambda item: item[1], reverse=True
        )
        return [(c, float(s)) for c, s in ranked[:top_k] if s > 0]
