"""Prebuilt persistent index for a document source.

A prebuilt index bundles parsed documents, chunks, and precomputed embedding
vectors so a run can skip document loading, chunking, and document embedding.
Only the user's query is embedded during retrieval.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import PROJECT_ROOT, Settings
from ..documents import load_documents as _load_documents
from ..logging_config import get_logger
from ..retrieval.chunking import chunk_document
from ..retrieval.vector import embed_texts
from ..state.models import Chunk, Document

log = get_logger("retrieval.prebuilt")

PREBUILT_DIR = PROJECT_ROOT / ".data" / "prebuilt"


@dataclass
class PrebuiltIndex:
    name: str
    documents: list[Document]
    chunks: list[Chunk]
    vectors: dict[str, list[float]]
    metadata: dict[str, Any]


def _prebuilt_path(name: str) -> Path:
    return PREBUILT_DIR / name


def prebuilt_exists(name: str) -> bool:
    path = _prebuilt_path(name)
    return (path / "metadata.json").exists() and (path / "vectors.json").exists()


def build_prebuilt_index(
    name: str, settings: Settings, documents_input: list[str]
) -> PrebuiltIndex:
    """Load, chunk, and embed a document source once, for reuse across runs."""
    documents, failures = _load_documents(documents_input, simulate_failure_for="")
    if failures:
        log.warning("prebuilt.load_failures", name=name, failures=len(failures))
    if not documents:
        raise RuntimeError(
            f"prebuilt index '{name}': no documents could be loaded from {documents_input}"
        )

    chunks: list[Chunk] = []
    for doc in documents:
        chunks.extend(chunk_document(doc, max_chars=settings.chunk_max_chars))

    if not chunks:
        raise RuntimeError(f"prebuilt index '{name}': no chunks produced")

    log.info("prebuilt.embedding", name=name, chunks=len(chunks))
    vectors = embed_texts(settings, [c.text for c in chunks])

    metadata = {
        "name": name,
        "document_count": len(documents),
        "chunk_count": len(chunks),
        "vector_dim": len(vectors[0]) if vectors else 0,
        "sources": documents_input,
    }

    return PrebuiltIndex(
        name=name,
        documents=documents,
        chunks=chunks,
        vectors={c.chunk_id: v for c, v in zip(chunks, vectors)},
        metadata=metadata,
    )


def save_prebuilt_index(index: PrebuiltIndex) -> Path:
    """Persist a prebuilt index to disk as JSON."""
    path = _prebuilt_path(index.name)
    path.mkdir(parents=True, exist_ok=True)

    def _serialize(obj: Any) -> Any:
        if hasattr(obj, "model_dump"):
            return obj.model_dump(mode="json")
        raise TypeError(f"cannot serialize {type(obj)}")

    (path / "metadata.json").write_text(
        json.dumps(index.metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (path / "documents.json").write_text(
        json.dumps([_serialize(d) for d in index.documents], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (path / "chunks.json").write_text(
        json.dumps([_serialize(c) for c in index.chunks], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (path / "vectors.json").write_text(
        json.dumps(index.vectors, ensure_ascii=False), encoding="utf-8"
    )
    log.info("prebuilt.saved", name=index.name, path=str(path))
    return path


def load_prebuilt_index(name: str) -> PrebuiltIndex:
    """Load a prebuilt index from disk."""
    path = _prebuilt_path(name)
    metadata = json.loads((path / "metadata.json").read_text(encoding="utf-8"))
    documents = [
        Document.model_validate(d)
        for d in json.loads((path / "documents.json").read_text(encoding="utf-8"))
    ]
    chunks = [
        Chunk.model_validate(c)
        for c in json.loads((path / "chunks.json").read_text(encoding="utf-8"))
    ]
    vectors = json.loads((path / "vectors.json").read_text(encoding="utf-8"))
    return PrebuiltIndex(
        name=name,
        documents=documents,
        chunks=chunks,
        vectors=vectors,
        metadata=metadata,
    )


def find_prebuilt_for_chunks(chunks: list[Chunk]) -> PrebuiltIndex | None:
    """Return any prebuilt index whose chunk set exactly matches ``chunks``."""
    if not PREBUILT_DIR.exists():
        return None
    chunk_ids = {c.chunk_id for c in chunks}
    for path in PREBUILT_DIR.iterdir():
        if not (path / "metadata.json").exists():
            continue
        try:
            prebuilt = load_prebuilt_index(path.name)
            if {c.chunk_id for c in prebuilt.chunks} == chunk_ids:
                return prebuilt
        except Exception:  # noqa: BLE001 - best-effort match
            continue
    return None
