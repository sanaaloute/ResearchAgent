"""Tests for the content-derived retrieval-index namespace of a corpus."""
from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest

from app.models.document import Document
from app.models.folder import Folder
from app.models.workspace import Workspace
from app.services.research_service import (
    corpus_index_namespace,
    materialize_workspace_corpus,
)
from app.services.storage import get_storage, parsed_key
from ingest_fixtures import pipeline_env, seeded  # noqa: F401  (fixtures)


def _doc(doc_id: str, updated: str) -> Document:
    return Document(
        id=doc_id,
        updated_at=datetime.fromisoformat(updated).replace(tzinfo=timezone.utc),
    )


def test_namespace_is_stable_for_unchanged_corpus():
    docs = [_doc("d1", "2026-07-01T10:00:00"), _doc("d2", "2026-07-02T10:00:00")]
    first = corpus_index_namespace("ws-1", docs)
    # Order of the input list must not matter (sorted internally).
    second = corpus_index_namespace("ws-1", list(reversed(docs)))
    assert first == second
    assert first.startswith("ws-ws-1-")


def test_namespace_changes_when_document_updated():
    before = corpus_index_namespace("ws-1", [_doc("d1", "2026-07-01T10:00:00")])
    after = corpus_index_namespace("ws-1", [_doc("d1", "2026-07-02T10:00:00")])
    assert before != after


def test_namespace_changes_when_membership_changes():
    base = [_doc("d1", "2026-07-01T10:00:00")]
    added = base + [_doc("d2", "2026-07-01T10:00:00")]
    assert corpus_index_namespace("ws-1", base) != corpus_index_namespace("ws-1", added)


def test_namespace_scoped_per_workspace():
    docs = [_doc("d1", "2026-07-01T10:00:00")]
    assert corpus_index_namespace("ws-1", docs) != corpus_index_namespace("ws-2", docs)


# ---------------------------------------------------------------------------
# Selection-scoped corpus materialization
# ---------------------------------------------------------------------------


def _seed_ready_document(
    seed: dict, filename: str, text: str = "# Doc\n\nSome content.\n", folder_id: str | None = None
) -> str:
    session = seed["sync_sessions"]()
    try:
        document = Document(
            workspace_id=seed["workspace_id"],
            uploader_id=seed["user_id"],
            filename=filename,
            stored_path="unused",
            status="ready",
            size_bytes=len(text),
            folder_id=folder_id,
        )
        session.add(document)
        session.flush()
        key = parsed_key(
            org_id=seed["org_id"],
            workspace_id=seed["workspace_id"],
            document_id=document.id,
            filename=filename,
        )
        get_storage().save(key, text.encode("utf-8"))
        document.parsed_text_path = key
        session.commit()
        return document.id
    finally:
        session.close()


def _materialize(seed: dict, **kwargs):
    session = seed["sync_sessions"]()
    try:
        return materialize_workspace_corpus(session, seed["workspace_id"], **kwargs)
    finally:
        session.close()


def test_materialize_without_selection_uses_all_ready_documents(seeded: dict) -> None:
    first = _seed_ready_document(seeded, "a.md")
    second = _seed_ready_document(seeded, "b.md")
    tmpdir, _, count, namespace = _materialize(seeded)
    with tmpdir:
        assert count == 2
        assert set(os.listdir(tmpdir.name)) == {f"doc-{first}.md", f"doc-{second}.md"}
    assert namespace == corpus_index_namespace(
        seeded["workspace_id"], _docs_by_ids(seeded, [first, second])
    )


def _docs_by_ids(seed: dict, ids: list[str]) -> list[Document]:
    session = seed["sync_sessions"]()
    try:
        return [session.get(Document, doc_id) for doc_id in ids]  # type: ignore[misc]
    finally:
        session.close()


def test_materialize_with_document_selection(seeded: dict) -> None:
    selected = _seed_ready_document(seeded, "a.md")
    _seed_ready_document(seeded, "b.md")
    tmpdir, _, count, namespace = _materialize(seeded, document_ids=[selected])
    with tmpdir:
        assert count == 1
        assert os.listdir(tmpdir.name) == [f"doc-{selected}.md"]
    # The namespace reflects the final selected list, not the whole workspace.
    assert namespace == corpus_index_namespace(
        seeded["workspace_id"], _docs_by_ids(seeded, [selected])
    )


def test_materialize_selection_expands_folder_tree(seeded: dict) -> None:
    session = seeded["sync_sessions"]()
    try:
        parent = Folder(workspace_id=seeded["workspace_id"], parent_id=None, name="P")
        session.add(parent)
        session.flush()
        child = Folder(workspace_id=seeded["workspace_id"], parent_id=parent.id, name="C")
        session.add(child)
        session.commit()
        parent_id, child_id = parent.id, child.id
    finally:
        session.close()
    in_parent = _seed_ready_document(seeded, "a.md", folder_id=parent_id)
    in_child = _seed_ready_document(seeded, "b.md", folder_id=child_id)
    _seed_ready_document(seeded, "c.md")  # at root: outside the selection
    tmpdir, _, count, _ = _materialize(seeded, folder_ids=[parent_id])
    with tmpdir:
        assert count == 2
        assert set(os.listdir(tmpdir.name)) == {f"doc-{in_child}.md", f"doc-{in_parent}.md"}


def test_materialize_selection_rejects_foreign_document(seeded: dict) -> None:
    session = seeded["sync_sessions"]()
    try:
        other = Workspace(org_id=seeded["org_id"], name="Other", description="")
        session.add(other)
        session.flush()
        foreign = Document(
            workspace_id=other.id,
            uploader_id=seeded["user_id"],
            filename="x.md",
            stored_path="x",
            status="ready",
        )
        session.add(foreign)
        session.commit()
        foreign_id = foreign.id
    finally:
        session.close()
    with pytest.raises(ValueError, match="not found in this workspace"):
        _materialize(seeded, document_ids=[foreign_id])


def test_materialize_selection_rejects_not_ready_document(seeded: dict) -> None:
    session = seeded["sync_sessions"]()
    try:
        document = Document(
            workspace_id=seeded["workspace_id"],
            uploader_id=seeded["user_id"],
            filename="raw.md",
            stored_path="x",
            status="parsing",
        )
        session.add(document)
        session.commit()
        document_id = document.id
    finally:
        session.close()
    with pytest.raises(ValueError, match="not ready"):
        _materialize(seeded, document_ids=[document_id])


def test_materialize_selection_rejects_empty_selection(seeded: dict) -> None:
    with pytest.raises(ValueError, match="no ready documents in selection"):
        _materialize(seeded, document_ids=[])


def test_materialize_selection_rejects_unknown_folder(seeded: dict) -> None:
    with pytest.raises(ValueError, match="not found in this workspace"):
        _materialize(seeded, folder_ids=["00000000-0000-0000-0000-000000000000"])
