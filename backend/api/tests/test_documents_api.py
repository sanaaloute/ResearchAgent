"""API tests for the documents router (sqlite + eager Celery + local storage)."""
from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db.session import get_db
from app.deps import get_current_user
from app.models.billing import Plan, Subscription
from app.models.user import User
from app.routers.documents import router as documents_router
from ingest_fixtures import pipeline_env, seeded  # noqa: F401  (fixtures)

GOOD_MD = b"# Onboarding Guide\n\nApples and oranges both appear in this guide.\n"


@pytest.fixture
def client(seeded: dict):
    """TestClient with the documents router, auth/db overridden to test doubles."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{seeded['db_path']}")
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def override_db() -> AsyncIterator[AsyncSession]:
        async with sessions() as session:
            yield session

    async def override_user() -> User:
        return User(
            id=seeded["user_id"],
            email="editor@acme.test",
            full_name="Ed Itor",
            is_active=True,
            is_superadmin=False,
        )

    app = FastAPI()
    app.include_router(documents_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user

    with TestClient(app) as test_client:
        test_client.seed = seeded  # type: ignore[attr-defined]
        yield test_client


def _upload(client: TestClient, filename: str, content: bytes, content_type: str):
    workspace_id = client.seed["workspace_id"]  # type: ignore[attr-defined]
    return client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        files={"file": (filename, content, content_type)},
    )


# ---------------------------------------------------------------------------
# Happy path: upload → ready, list, get, preview, reindex, delete
# ---------------------------------------------------------------------------
def test_upload_ingests_to_ready(client: TestClient) -> None:
    response = _upload(client, "guide.md", GOOD_MD, "text/markdown")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["filename"] == "guide.md"
    assert body["status"] == "ready"  # eager ingestion ran inline
    assert body["chunk_count"] >= 1
    assert body["error"] is None

    document_id = body["id"]

    listing = client.get(f"/api/v1/workspaces/{client.seed['workspace_id']}/documents")  # type: ignore[attr-defined]
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["id"] == document_id

    fetched = client.get(f"/api/v1/documents/{document_id}")
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "ready"

    preview = client.get(f"/api/v1/documents/{document_id}/preview")
    assert preview.status_code == 200
    payload = preview.json()
    assert "Onboarding Guide" in payload["parsed_markdown"]
    assert len(payload["chunks"]) == payload["document"]["chunk_count"]
    assert payload["chunks"][0]["chunk_uid"].startswith(f"{document_id}#")

    reindexed = client.post(f"/api/v1/documents/{document_id}/reindex")
    assert reindexed.status_code == 202
    assert reindexed.json()["status"] == "ready"

    deleted = client.delete(f"/api/v1/documents/{document_id}")
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/documents/{document_id}").status_code == 404


# ---------------------------------------------------------------------------
# Upload validation
# ---------------------------------------------------------------------------
def test_upload_rejects_bad_extension(client: TestClient) -> None:
    response = _upload(client, "evil.exe", b"MZ\x90\x00\x03", "application/octet-stream")
    assert response.status_code == 422
    assert "unsupported file type" in response.json()["detail"]


def test_upload_rejects_magic_byte_mismatch(client: TestClient) -> None:
    # Plain text bytes in a .pdf costume.
    response = _upload(client, "fake.pdf", b"just some text", "application/pdf")
    assert response.status_code == 422
    assert "signature" in response.json()["detail"]


def test_upload_rejects_oversize(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "max_upload_mb", 1)
    big = b"# Big\n\n" + (b"filler paragraph. " * 200_000)  # ~3.6 MB
    response = _upload(client, "big.md", big, "text/markdown")
    assert response.status_code == 413
    assert "upload limit" in response.json()["detail"]


def test_upload_rejects_empty_file(client: TestClient) -> None:
    response = _upload(client, "empty.md", b"", "text/markdown")
    assert response.status_code == 422


def test_upload_sanitizes_filename(client: TestClient) -> None:
    response = _upload(client, "../../evil path/guide.md", GOOD_MD, "text/markdown")
    assert response.status_code == 201, response.text
    assert response.json()["filename"] == "guide.md"


# ---------------------------------------------------------------------------
# Quota enforcement
# ---------------------------------------------------------------------------
def test_upload_quota_exceeded_returns_402(client: TestClient) -> None:
    seeded = client.seed  # type: ignore[attr-defined]
    session = seeded["sync_sessions"]()
    try:
        plan = Plan(
            name="ZeroDocs",
            price_monthly_cents=0,
            quotas={
                "documents": 0,
                "storage_mb": 100,
                "research_runs_monthly": 5,
                "tokens_monthly": 1000,
                "seats": 2,
            },
            is_active=True,
        )
        session.add(plan)
        session.flush()
        session.add(Subscription(org_id=seeded["org_id"], plan_id=plan.id, status="active"))
        session.commit()
    finally:
        session.close()

    response = _upload(client, "guide.md", GOOD_MD, "text/markdown")
    assert response.status_code == 402
    assert "documents" in response.json()["detail"]


# ---------------------------------------------------------------------------
# Access control
# ---------------------------------------------------------------------------
def test_unknown_workspace_is_404(client: TestClient) -> None:
    response = client.post(
        "/api/v1/workspaces/00000000-0000-0000-0000-000000000000/documents",
        files={"file": ("guide.md", GOOD_MD, "text/markdown")},
    )
    assert response.status_code == 404


def test_unknown_document_is_404(client: TestClient) -> None:
    response = client.get("/api/v1/documents/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404
