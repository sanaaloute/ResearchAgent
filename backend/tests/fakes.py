"""Test-only in-memory fake of the ``pymilvus.MilvusClient`` boundary.

Mirrors exactly the methods ``src.retrieval.vector.MilvusVectorStore`` uses
(collection lifecycle + insert/search), with brute-force cosine ranking, so
the hybrid retrieval path can run without a real Milvus server.
"""
from __future__ import annotations

import numpy as np


class FakeMilvusClient:
    """In-memory stand-in for ``pymilvus.MilvusClient`` (tests only).

    State is shared per ``uri`` across instances so tests can exercise the
    cross-worker collection-reuse path (two ``MilvusVectorStore`` objects
    attaching to the same collection).  Call ``reset()`` for isolation.
    """

    _SHARED: dict[str, dict[str, dict[str, list[float]]]] = {}

    def __init__(self, uri: str = "", **kwargs) -> None:
        self.uri = uri
        self._collections = FakeMilvusClient._SHARED.setdefault(uri, {})

    @classmethod
    def reset(cls) -> None:
        cls._SHARED.clear()

    def has_collection(self, collection_name: str) -> bool:
        return collection_name in self._collections

    def create_collection(self, collection_name: str, **kwargs) -> None:
        self._collections.setdefault(collection_name, {})

    def drop_collection(self, collection_name: str) -> None:
        self._collections.pop(collection_name, None)

    def get_collection_stats(self, collection_name: str) -> dict:
        return {"row_count": len(self._collections.get(collection_name, {}))}

    def insert(self, collection_name: str, data: list[dict]) -> None:
        store = self._collections.setdefault(collection_name, {})
        for row in data:
            store[row["chunk_id"]] = list(row["vector"])

    def search(
        self,
        collection_name: str,
        data: list[list[float]],
        limit: int,
        output_fields: list[str] | None = None,
        **kwargs,
    ) -> list[list[dict]]:
        store = self._collections.get(collection_name, {})
        if not store:
            return [[]]
        ids = list(store)
        mat = np.array([store[i] for i in ids], dtype=np.float32)
        q = np.array(data[0], dtype=np.float32)
        denom = (np.linalg.norm(mat, axis=1) * np.linalg.norm(q)) + 1e-12
        sims = (mat @ q) / denom
        order = np.argsort(-sims)[:limit]
        return [[{"entity": {"chunk_id": ids[int(i)]}} for i in order]]

    def close(self) -> None:
        return None
