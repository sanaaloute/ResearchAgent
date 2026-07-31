"""End-to-end ingestion tests: task pipeline against sqlite + local storage."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document import Document, DocumentChunk
from app.services import indexing
from app.services.storage import get_storage, original_key
from app.worker.tasks import delete_document_assets, ingest_document, reindex_document
from ingest_fixtures import pipeline_env, seeded  # noqa: F401  (fixtures)

APPLE_MD = "# Fruit Notes\n\nApples are crisp and sweet orchard fruit.\n"
BANANA_MD = "# Tropical\n\nBananas are soft tropical fruit rich in potassium.\n"


def _seed_document(seeded: dict, filename: str, content: bytes) -> str:
    """Persist a Document row plus its original file; returns the document id."""
    session: Session = seeded["sync_sessions"]()
    try:
        document = Document(
            workspace_id=seeded["workspace_id"],
            uploader_id=seeded["user_id"],
            filename=filename,
            stored_path="",
            content_type="text/markdown",
            size_bytes=len(content),
            status="uploaded",
        )
        session.add(document)
        session.flush()
        key = original_key(
            org_id=seeded["org_id"],
            workspace_id=seeded["workspace_id"],
            document_id=document.id,
            filename=filename,
        )
        document.stored_path = get_storage().save(key, content)
        session.commit()
        return document.id
    finally:
        session.close()


def _get_document(seeded: dict, document_id: str) -> Document:
    session: Session = seeded["sync_sessions"]()
    try:
        document = session.get(Document, document_id)
        assert document is not None
        session.expunge(document)
        return document
    finally:
        session.close()


def test_celery_app_honors_always_eager_env(monkeypatch) -> None:
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
    from app.worker.celery_app import create_celery_app

    app = create_celery_app()
    assert app.conf.task_always_eager is True
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "false")
    assert create_celery_app().conf.task_always_eager is False


def test_ingest_document_happy_path(seeded: dict) -> None:
    document_id = _seed_document(seeded, "apple.md", APPLE_MD.encode())

    result = ingest_document.run(document_id)
    assert result["status"] == "ready"

    document = _get_document(seeded, document_id)
    assert document.status == "ready"
    assert document.error is None
    assert document.chunk_count > 0
    assert document.parsed_text_path is not None

    # Parsed markdown is stored under the parsed/ prefix.
    storage = get_storage()
    assert storage.exists(document.parsed_text_path)
    parsed_text = storage.read_bytes(document.parsed_text_path).decode()
    assert "Apples are crisp" in parsed_text

    # Chunks are persisted with exact offsets into the normalized text.
    session: Session = seeded["sync_sessions"]()
    try:
        chunks = (
            session.execute(
                select(DocumentChunk)
                .where(DocumentChunk.document_id == document_id)
                .order_by(DocumentChunk.chunk_index)
            )
            .scalars()
            .all()
        )
        assert len(chunks) == document.chunk_count
        assert chunks[0].chunk_uid == f"{document_id}#1"
        assert chunks[0].heading_path == "Fruit Notes"
        assert "Apples are crisp" in chunks[0].text
        assert chunks[0].end_offset > chunks[0].start_offset
    finally:
        session.close()


def test_ingest_then_search_returns_right_chunk(seeded: dict) -> None:
    apple_id = _seed_document(seeded, "apple.md", APPLE_MD.encode())
    banana_id = _seed_document(seeded, "banana.md", BANANA_MD.encode())
    ingest_document.run(apple_id)
    ingest_document.run(banana_id)

    results = indexing.search(seeded["workspace_id"], "potassium tropical", top_k=5)
    assert results, "expected at least one search hit"
    assert results[0].document_id == banana_id
    assert "Bananas" in results[0].text
    assert results[0].score > 0


def test_ingest_failure_marks_document_failed(seeded: dict) -> None:
    # A .pdf with no PDF signature fails parsing with a helpful message.
    document_id = _seed_document(seeded, "broken.pdf", b"definitely not a pdf")

    result = ingest_document.run(document_id)  # must not raise
    assert result["status"] == "failed"

    document = _get_document(seeded, document_id)
    assert document.status == "failed"
    assert document.error is not None
    assert "pdf" in document.error.lower()


def test_ingest_missing_document_is_contained(seeded: dict) -> None:
    result = ingest_document.run("00000000-0000-0000-0000-000000000000")
    assert result["status"] == "failed"
    assert "not found" in result["error"]


def test_reindex_rebuilds_chunks(seeded: dict) -> None:
    document_id = _seed_document(seeded, "apple.md", APPLE_MD.encode())
    ingest_document.run(document_id)
    before = _get_document(seeded, document_id)
    assert before.status == "ready"

    result = reindex_document.run(document_id)
    assert result["status"] == "ready"
    after = _get_document(seeded, document_id)
    assert after.status == "ready"
    assert after.chunk_count == before.chunk_count

    # Search still works after reindexing.
    results = indexing.search(seeded["workspace_id"], "orchard fruit")
    assert results and results[0].document_id == document_id


def test_delete_document_assets_removes_everything(seeded: dict) -> None:
    document_id = _seed_document(seeded, "apple.md", APPLE_MD.encode())
    ingest_document.run(document_id)
    document = _get_document(seeded, document_id)
    stored_path = document.stored_path
    parsed_path = document.parsed_text_path

    result = delete_document_assets.run(document_id)
    assert result["status"] == "deleted"

    session: Session = seeded["sync_sessions"]()
    try:
        assert session.get(Document, document_id) is None
        remaining = (
            session.execute(
                select(DocumentChunk).where(DocumentChunk.document_id == document_id)
            )
            .scalars()
            .all()
        )
        assert remaining == []
    finally:
        session.close()

    storage = get_storage()
    assert not storage.exists(stored_path)
    assert parsed_path is None or not storage.exists(parsed_path)
    results = indexing.search(seeded["workspace_id"], "orchard fruit")
    assert all(hit.document_id != document_id for hit in results)
