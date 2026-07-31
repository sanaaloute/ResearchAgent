"""Test-only in-memory fake of the Milvus client used by app.services.indexing.

Mirrors exactly the methods ``_MilvusVectors`` (and ``_connect_milvus``) use,
with brute-force cosine ranking, so the ingestion pipeline can run without a
real Milvus server.
"""
from __future__ import annotations

import re

import numpy as np


class FakeMilvusClient:
    """In-memory stand-in for ``pymilvus.MilvusClient`` (API tests only)."""

    def __init__(self, uri: str = "", **kwargs) -> None:
        self.uri = uri
        self._collections: dict[str, dict[str, dict]] = {}

    def list_collections(self) -> list[str]:
        return list(self._collections)

    def has_collection(self, collection_name: str) -> bool:
        return collection_name in self._collections

    def create_collection(self, collection_name: str, **kwargs) -> None:
        self._collections.setdefault(collection_name, {})

    def drop_collection(self, collection_name: str) -> None:
        self._collections.pop(collection_name, None)

    def upsert(self, collection_name: str, data: list[dict]) -> None:
        store = self._collections.setdefault(collection_name, {})
        for row in data:
            store[row["uid"]] = {
                "vector": list(row["vector"]),
                "document_id": row["document_id"],
            }

    def search(
        self,
        collection_name: str,
        data: list[list[float]],
        limit: int,
        output_fields: list[str] | None = None,
        filter: str = "",
        **kwargs,
    ) -> list[list[dict]]:
        store = self._collections.get(collection_name, {})
        if not store:
            return [[]]
        uids = list(store)
        in_match = re.search(r"document_id in \[([^\]]*)\]", filter)
        eq_match = re.search(r'document_id == "([^"]*)"', filter)
        if in_match:
            wanted = set(re.findall(r'"([^"]*)"', in_match.group(1)))
            uids = [uid for uid in uids if store[uid]["document_id"] in wanted]
        elif eq_match:
            uids = [
                uid for uid in uids if store[uid]["document_id"] == eq_match.group(1)
            ]
        if not uids:
            return [[]]
        mat = np.array([store[u]["vector"] for u in uids], dtype=np.float32)
        q = np.array(data[0], dtype=np.float32)
        denom = (np.linalg.norm(mat, axis=1) * np.linalg.norm(q)) + 1e-12
        sims = (mat @ q) / denom
        order = np.argsort(-sims)[:limit]
        return [[{"id": uids[int(i)]} for i in order]]

    def delete(self, collection_name: str, filter: str = "", **kwargs) -> None:
        store = self._collections.get(collection_name, {})
        match = re.search(r'document_id == "([^"]*)"', filter)
        if not match:
            return
        document_id = match.group(1)
        for uid in [
            uid for uid, row in store.items() if row["document_id"] == document_id
        ]:
            del store[uid]

    def close(self) -> None:
        return None
