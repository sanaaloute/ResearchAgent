"""API tests for the folders router and folder-aware document listing/moves."""
from __future__ import annotations

import importlib.util
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.session import get_db
from app.deps import get_current_user
from app.models.document import Document
from app.models.folder import Folder
from app.models.user import User
from app.models.workspace import Workspace
from app.routers.documents import router as documents_router
from app.routers.folders import router as folders_router
from ingest_fixtures import pipeline_env, seeded  # noqa: F401  (fixtures)

GOOD_MD = b"# Onboarding Guide\n\nApples and oranges both appear in this guide.\n"


@pytest.fixture
def client(seeded: dict):
    """TestClient with documents+folders routers, auth/db overridden to doubles."""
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
    app.include_router(folders_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user

    with TestClient(app) as test_client:
        test_client.seed = seeded  # type: ignore[attr-defined]
        yield test_client


def _workspace_id(client: TestClient) -> str:
    return client.seed["workspace_id"]  # type: ignore[attr-defined]


def _create_folder(client: TestClient, name: str, parent_id: str | None = None) -> dict:
    response = client.post(
        f"/api/v1/workspaces/{_workspace_id(client)}/folders",
        json={"name": name, "parent_id": parent_id},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _upload(client: TestClient, filename: str, content: bytes = GOOD_MD) -> dict:
    response = client.post(
        f"/api/v1/workspaces/{_workspace_id(client)}/documents",
        files={"file": (filename, content, "text/markdown")},
    )
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# Folder CRUD
# ---------------------------------------------------------------------------
def test_folder_crud_and_flat_listing(client: TestClient) -> None:
    root = _create_folder(client, "Policies")
    assert root["parent_id"] is None
    child = _create_folder(client, "2026", parent_id=root["id"])
    assert child["parent_id"] == root["id"]

    listing = client.get(f"/api/v1/workspaces/{_workspace_id(client)}/folders")
    assert listing.status_code == 200
    folders = listing.json()
    assert isinstance(folders, list)
    assert {f["name"] for f in folders} == {"Policies", "2026"}
    assert all(
        set(f) >= {"id", "workspace_id", "parent_id", "name", "created_at"}
        for f in folders
    )

    renamed = client.patch(f"/api/v1/folders/{child['id']}", json={"name": "2027"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "2027"

    moved = client.patch(f"/api/v1/folders/{child['id']}", json={"parent_id": None})
    assert moved.status_code == 200
    assert moved.json()["parent_id"] is None

    assert client.delete(f"/api/v1/folders/{child['id']}").status_code == 204
    assert client.delete(f"/api/v1/folders/{root['id']}").status_code == 204
    assert client.get(f"/api/v1/workspaces/{_workspace_id(client)}/folders").json() == []


def test_folder_root_name_uniqueness(client: TestClient) -> None:
    _create_folder(client, "Policies")
    duplicate = client.post(
        f"/api/v1/workspaces/{_workspace_id(client)}/folders", json={"name": "Policies"}
    )
    assert duplicate.status_code == 409

    # Same name under different parents (and under a parent vs root) is fine.
    first = _create_folder(client, "Archive A")
    second = _create_folder(client, "Archive B")
    _create_folder(client, "Policies", parent_id=first["id"])
    conflict = client.post(
        f"/api/v1/workspaces/{_workspace_id(client)}/folders",
        json={"name": "Policies", "parent_id": first["id"]},
    )
    assert conflict.status_code == 409
    ok = client.post(
        f"/api/v1/workspaces/{_workspace_id(client)}/folders",
        json={"name": "Policies", "parent_id": second["id"]},
    )
    assert ok.status_code == 201


def test_folder_move_cycle_rejected(client: TestClient) -> None:
    parent = _create_folder(client, "Parent")
    child = _create_folder(client, "Child", parent_id=parent["id"])
    grandchild = _create_folder(client, "Grandchild", parent_id=child["id"])

    onto_self = client.patch(f"/api/v1/folders/{parent['id']}", json={"parent_id": parent["id"]})
    assert onto_self.status_code == 400

    onto_child = client.patch(f"/api/v1/folders/{parent['id']}", json={"parent_id": child["id"]})
    assert onto_child.status_code == 400

    onto_grandchild = client.patch(
        f"/api/v1/folders/{parent['id']}", json={"parent_id": grandchild["id"]}
    )
    assert onto_grandchild.status_code == 400

    # A genuine move still works.
    moved = client.patch(f"/api/v1/folders/{child['id']}", json={"parent_id": None})
    assert moved.status_code == 200
    assert moved.json()["parent_id"] is None


def test_folder_delete_nonempty_conflict(client: TestClient) -> None:
    with_subfolder = _create_folder(client, "HasSub")
    _create_folder(client, "Sub", parent_id=with_subfolder["id"])
    response = client.delete(f"/api/v1/folders/{with_subfolder['id']}")
    assert response.status_code == 409

    with_document = _create_folder(client, "HasDoc")
    document = _upload(client, "guide.md")
    moved = client.post(
        f"/api/v1/workspaces/{_workspace_id(client)}/documents/move",
        json={"document_ids": [document["id"]], "folder_id": with_document["id"]},
    )
    assert moved.status_code == 200, moved.text
    response = client.delete(f"/api/v1/folders/{with_document['id']}")
    assert response.status_code == 409


def test_folder_unknown_and_foreign_parent(client: TestClient) -> None:
    missing = client.post(
        f"/api/v1/workspaces/{_workspace_id(client)}/folders",
        json={"name": "X", "parent_id": "00000000-0000-0000-0000-000000000000"},
    )
    assert missing.status_code == 404

    session = client.seed["sync_sessions"]()  # type: ignore[attr-defined]
    try:
        other = Workspace(org_id=client.seed["org_id"], name="Other", description="")  # type: ignore[attr-defined]
        session.add(other)
        session.flush()
        foreign = Folder(workspace_id=other.id, parent_id=None, name="Foreign")
        session.add(foreign)
        session.commit()
        foreign_id = foreign.id
    finally:
        session.close()
    response = client.post(
        f"/api/v1/workspaces/{_workspace_id(client)}/folders",
        json={"name": "X", "parent_id": foreign_id},
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Document list filters + move endpoint
# ---------------------------------------------------------------------------
def test_documents_list_folder_q_and_sort(client: TestClient) -> None:
    alpha = _upload(client, "alpha.md")
    beta = _upload(client, "Beta.md", GOOD_MD + b"More bytes here.\n")
    folder = _create_folder(client, "Folder A")
    client.post(
        f"/api/v1/workspaces/{_workspace_id(client)}/documents/move",
        json={"document_ids": [alpha["id"]], "folder_id": folder["id"]},
    )

    base = f"/api/v1/workspaces/{_workspace_id(client)}/documents"

    in_folder = client.get(base, params={"folder_id": folder["id"]})
    assert [d["filename"] for d in in_folder.json()["items"]] == ["alpha.md"]
    assert in_folder.json()["items"][0]["folder_id"] == folder["id"]

    at_root = client.get(base, params={"folder_id": "root"})
    assert [d["filename"] for d in at_root.json()["items"]] == ["Beta.md"]

    everything = client.get(base)
    assert everything.json()["total"] == 2

    by_q = client.get(base, params={"q": "ALPHA"})
    assert [d["filename"] for d in by_q.json()["items"]] == ["alpha.md"]

    by_name = client.get(base, params={"sort": "name_asc"})
    assert [d["filename"] for d in by_name.json()["items"]] == ["alpha.md", "Beta.md"]

    by_size = client.get(base, params={"sort": "size_desc"})
    assert [d["filename"] for d in by_size.json()["items"]] == ["Beta.md", "alpha.md"]

    bad_sort = client.get(base, params={"sort": "nonsense"})
    assert bad_sort.status_code == 400


def test_move_documents_validation(client: TestClient) -> None:
    alpha = _upload(client, "alpha.md")
    beta = _upload(client, "beta.md")
    folder = _create_folder(client, "Target")

    base = f"/api/v1/workspaces/{_workspace_id(client)}/documents/move"

    moved = client.post(
        base, json={"document_ids": [alpha["id"], beta["id"]], "folder_id": folder["id"]}
    )
    assert moved.status_code == 200, moved.text
    assert moved.json() == {"moved": 2}
    fetched = client.get(f"/api/v1/documents/{alpha['id']}")
    assert fetched.json()["folder_id"] == folder["id"]

    back_to_root = client.post(base, json={"document_ids": [alpha["id"]], "folder_id": None})
    assert back_to_root.status_code == 200
    assert client.get(f"/api/v1/documents/{alpha['id']}").json()["folder_id"] is None

    missing_folder = client.post(
        base,
        json={"document_ids": [alpha["id"]], "folder_id": "00000000-0000-0000-0000-000000000000"},
    )
    assert missing_folder.status_code == 404

    missing_document = client.post(
        base,
        json={"document_ids": ["00000000-0000-0000-0000-000000000000"], "folder_id": None},
    )
    assert missing_document.status_code == 404

    # Foreign workspace folder and document are both rejected.
    session = client.seed["sync_sessions"]()  # type: ignore[attr-defined]
    try:
        other = Workspace(org_id=client.seed["org_id"], name="Other", description="")  # type: ignore[attr-defined]
        session.add(other)
        session.flush()
        foreign_folder = Folder(workspace_id=other.id, parent_id=None, name="F")
        foreign_doc = Document(
            workspace_id=other.id,
            uploader_id=client.seed["user_id"],  # type: ignore[attr-defined]
            filename="foreign.md",
            stored_path="x",
            status="ready",
        )
        session.add_all([foreign_folder, foreign_doc])
        session.commit()
        foreign_folder_id, foreign_doc_id = foreign_folder.id, foreign_doc.id
    finally:
        session.close()

    wrong_workspace_folder = client.post(
        base, json={"document_ids": [alpha["id"]], "folder_id": foreign_folder_id}
    )
    assert wrong_workspace_folder.status_code == 400

    foreign_document = client.post(
        base, json={"document_ids": [foreign_doc_id], "folder_id": None}
    )
    assert foreign_document.status_code == 404


# ---------------------------------------------------------------------------
# Migration module
# ---------------------------------------------------------------------------
def test_migration_module_imports() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "20260730_1600_document_folders.py"
    )
    spec = importlib.util.spec_from_file_location("migration_document_folders", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "e6a39c4d71b2"
    assert module.down_revision == "b4d21e7c9a05"
    assert callable(module.upgrade) and callable(module.downgrade)
