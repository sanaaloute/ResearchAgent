"""API tests for research runs, chat, capabilities, and reports.

Hermetic: sqlite (sync+async on one file), eager Celery, monkeypatched
LangGraph runner + fake LLM, fake embeddings, local storage in tmp_path.
"""
from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.session import get_db
from app.deps import get_current_user
from app.models.document import Document, DocumentChunk
from app.models.folder import Folder
from app.models.user import User
from app.models.workspace import Workspace
from app.routers.capabilities import router as capabilities_router
from app.routers.chat import router as chat_router
from app.routers.reports import router as reports_router
from app.routers.research import router as research_router
from app.services.storage import get_storage, parsed_key
from fakes import FakeMilvusClient
from ingest_fixtures import pipeline_env, seeded  # noqa: F401  (fixtures)

PARSED_TEXT = (
    "# Pricing Policy\n\nThe Pro plan costs 29 USD per month. "
    "It was introduced on 2024-01-15.\n\n## Discounts\n\nAnnual billing saves 20%.\n"
)

ENTERPRISE_TEXT = "# Enterprise Plan\n\nThe Enterprise plan costs 99 USD per month.\n"


class FakeLLM:
    """Deterministic LLM double with the LLMClient surface used by services."""

    model_name = "gpt-4o-mini"
    total_input_tokens = 120
    total_output_tokens = 45

    def invoke_json(self, system: str, user: str, model: type, retries: int = 1):
        data: dict[str, Any]
        if "summary" in system:
            data = {"summary": "The Pro plan costs 29 USD monthly.", "evidence_ids": ["E1"]}
        elif "key points" in system.lower() or "bullet" in system.lower():
            data = {"points": ["Pro costs 29 USD", "Annual saves 20%"], "evidence_ids": ["E1"]}
        elif "timeline" in system.lower():
            data = {
                "events": [{"date": "2024-01-15", "event": "Pro plan introduced"}],
                "evidence_ids": ["E1"],
            }
        elif "compare" in system.lower():
            data = {"comparison": "Both documents agree on pricing.", "evidence_ids": ["E1"]}
        else:  # chat
            data = {"answer": "The Pro plan costs **29 USD** per month.", "evidence_ids": ["E1"]}
        return model.model_validate(data)

    def invoke(self, system: str, user: str) -> str:
        return f"[translated] {user[:50]}"

    def stream(self, system: str, user: str):
        """Yield the canned chat answer in pieces, with an [E1] marker."""
        answer = "The Pro plan costs **29 USD** per month. [E1]"
        step = 13
        for start in range(0, len(answer), step):
            yield answer[start : start + step]


def _fake_payload(thread_id: str, status: str) -> dict[str, Any]:
    return {
        "thread_id": thread_id,
        "next": ["human_review"] if status == "waiting_review" else [],
        "status": status,
        "state": {
            "markdown": "# Report\n\nThe Pro plan costs 29 USD [doc-1].",
            "claims": [
                {
                    "type": "fact",
                    "statement": "Pro costs 29 USD",
                    "citations": [
                        {
                            "source_id": "doc-1",
                            "file": "pricing.md",
                            "location": "Pricing Policy",
                            "excerpt": "The Pro plan costs 29 USD per month.",
                            "verified": True,
                        }
                    ],
                }
            ],
            "limitations": [],
            "execution_trace": [
                {
                    "node": "planner",
                    "started_at": "2026-01-01T00:00:00",
                    "ended_at": "2026-01-01T00:00:01",
                    "status": "ok",
                    "detail": "",
                    "error": None,
                }
            ],
            "quality_issues": [],
            "citation_issues": [],
            "failed_sources": [],
            "error": None,
        },
    }


@pytest.fixture
def client(seeded: dict, monkeypatch: pytest.MonkeyPatch):
    """TestClient with research/chat/capabilities/reports routers on test doubles."""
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

    # Research worker: same sync DB, fake runner + LLM.
    monkeypatch.setattr(
        "app.worker.research_tasks.get_sync_session", seeded["sync_sessions"]
    )
    monkeypatch.setattr(
        "app.worker.research_tasks.build_llm_for_user", lambda user: (None, FakeLLM())
    )
    import src.runner as core_runner

    monkeypatch.setattr(
        core_runner, "start_run", lambda **kwargs: _fake_payload(kwargs["thread_id"], "waiting_review")
    )
    monkeypatch.setattr(
        core_runner,
        "resume_run",
        lambda thread_id, action, feedback="", **kwargs: _fake_payload(thread_id, "completed"),
    )
    # Chat + capabilities LLM (patch the names imported into each module).
    fake_factory = lambda user: (None, FakeLLM())  # noqa: E731
    monkeypatch.setattr("app.services.chat_service.build_llm_for_user", fake_factory)
    monkeypatch.setattr("app.services.capabilities.build_llm_for_user", fake_factory)
    # SSE/polling session factories must point at the test database.
    monkeypatch.setattr("app.routers.chat.async_session_factory", sessions)
    monkeypatch.setattr("app.routers.research.async_session_factory", sessions)

    app = FastAPI()
    for router in (research_router, chat_router, capabilities_router, reports_router):
        app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user

    with TestClient(app) as test_client:
        test_client.seed = seeded  # type: ignore[attr-defined]
        yield test_client


def _make_ready_document(
    seed: dict,
    filename: str = "pricing.md",
    text: str = PARSED_TEXT,
    folder_id: str | None = None,
) -> str:
    """Seed a READY document with persisted chunks, parsed text, and index entries."""
    session = seed["sync_sessions"]()
    try:
        document = Document(
            workspace_id=seed["workspace_id"],
            uploader_id=seed["user_id"],
            filename=filename,
            stored_path="unused",
            content_type="text/markdown",
            size_bytes=len(text),
            status="ready",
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

        from app.services.chunking import chunk_markdown
        from app.services import indexing

        chunks = chunk_markdown(document.id, text)
        for chunk in chunks:
            session.add(
                DocumentChunk(
                    document_id=document.id,
                    workspace_id=seed["workspace_id"],
                    chunk_index=chunk.chunk_index,
                    chunk_uid=chunk.chunk_uid,
                    heading_path=chunk.heading_path,
                    text=chunk.text,
                    start_offset=chunk.start,
                    end_offset=chunk.end,
                )
            )
        session.commit()
        indexing.index_chunks(seed["workspace_id"], chunks)
        return document.id
    finally:
        session.close()


@pytest.fixture
def ready_document(client: TestClient) -> str:
    """A READY document with persisted chunks, parsed text, and index entries."""
    return _make_ready_document(client.seed)  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# Research runs
# ---------------------------------------------------------------------------


def test_research_run_lifecycle(client: TestClient, ready_document: str) -> None:
    workspace_id = client.seed["workspace_id"]  # type: ignore[attr-defined]
    created = client.post(
        f"/api/v1/workspaces/{workspace_id}/research",
        json={"question": "What does the Pro plan cost?", "use_internet": False},
    )
    assert created.status_code == 201, created.text
    run = created.json()
    assert run["status"] == "awaiting_review"  # eager worker reached the interrupt
    assert run["report_markdown"].startswith("# Report")
    assert run["claims"][0]["citations"][0]["verified"] is True

    history = client.get(f"/api/v1/workspaces/{workspace_id}/research")
    assert history.status_code == 200
    assert history.json()["total"] == 1

    trace = client.get(f"/api/v1/research/{run['id']}/trace")
    assert trace.status_code == 200
    assert trace.json()["trace"]["execution_trace"][0]["node"] == "planner"

    # Approve → completes and produces a report.
    resumed = client.post(f"/api/v1/research/{run['id']}/resume", json={"action": "approve"})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "completed"

    reports = client.get(f"/api/v1/workspaces/{workspace_id}/reports")
    assert reports.status_code == 200
    assert reports.json()["total"] == 1
    report = reports.json()["items"][0]
    assert "29 USD" in report["markdown"]


def test_research_resume_conflict_when_not_awaiting(client: TestClient, ready_document: str) -> None:
    workspace_id = client.seed["workspace_id"]  # type: ignore[attr-defined]
    created = client.post(
        f"/api/v1/workspaces/{workspace_id}/research",
        json={"question": "Cost of Pro?"},
    )
    run_id = created.json()["id"]
    client.post(f"/api/v1/research/{run_id}/resume", json={"action": "approve"})
    conflict = client.post(f"/api/v1/research/{run_id}/resume", json={"action": "approve"})
    assert conflict.status_code == 409


def test_research_events_stream(client: TestClient, ready_document: str) -> None:
    workspace_id = client.seed["workspace_id"]  # type: ignore[attr-defined]
    created = client.post(
        f"/api/v1/workspaces/{workspace_id}/research",
        json={"question": "Cost of Pro?"},
    )
    run_id = created.json()["id"]
    events: list[str] = []
    with client.stream("GET", f"/api/v1/research/{run_id}/events") as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line:
                events.append(line)
            if "done" in line:
                break
    payload = "\n".join(events)
    assert "awaiting_review" in payload


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------


def test_chat_streams_cited_answer(client: TestClient, ready_document: str) -> None:
    workspace_id = client.seed["workspace_id"]  # type: ignore[attr-defined]
    created = client.post(
        f"/api/v1/workspaces/{workspace_id}/conversations", json={"title": "Pricing chat"}
    )
    assert created.status_code == 201, created.text
    conversation_id = created.json()["id"]

    events: list[dict[str, Any]] = []
    with client.stream(
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"content": "What does Pro cost?"},
    ) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[len("data: ") :]))

    # Real token streaming: several token events in order, carrying the raw
    # model output (inline [E1] marker included).
    token_texts = [e["text"] for e in events if e["type"] == "token"]
    assert len(token_texts) > 1
    assert "".join(token_texts) == "The Pro plan costs **29 USD** per month. [E1]"

    # Citations materialized from the [E1] marker, then a done event.
    citations_event = next(e for e in events if e["type"] == "citations")
    assert citations_event["citations"][0]["evidence_id"] == "E1"
    assert "29 USD" in citations_event["citations"][0]["excerpt"]
    types = [e["type"] for e in events]
    assert types.index("citations") > max(i for i, t in enumerate(types) if t == "token")
    assert any(e["type"] == "done" and e["message_id"] for e in events)

    # The persisted assistant message holds the marker-stripped answer.
    detail = client.get(f"/api/v1/conversations/{conversation_id}")
    assert detail.status_code == 200
    messages = detail.json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["content"] == "The Pro plan costs **29 USD** per month."
    assert messages[1]["citations"][0]["excerpt"]
    assert "29 USD" in messages[1]["citations"][0]["excerpt"]


def test_chat_lists_only_own_conversations(client: TestClient, ready_document: str) -> None:
    workspace_id = client.seed["workspace_id"]  # type: ignore[attr-defined]
    client.post(f"/api/v1/workspaces/{workspace_id}/conversations", json={"title": "Mine"})
    listing = client.get(f"/api/v1/workspaces/{workspace_id}/conversations")
    assert listing.status_code == 200
    assert listing.json()["total"] == 1


# ---------------------------------------------------------------------------
# Capabilities
# ---------------------------------------------------------------------------


def test_summarize_key_points_timeline(client: TestClient, ready_document: str) -> None:
    document_id = ready_document
    summarized = client.post(f"/api/v1/documents/{document_id}/summarize", json={"style": "brief"})
    assert summarized.status_code == 200, summarized.text
    assert "29 USD" in summarized.json()["output"]["summary"]
    assert summarized.json()["citations"][0]["excerpt"]

    points = client.post(f"/api/v1/documents/{document_id}/key-points")
    assert points.status_code == 200
    assert len(points.json()["output"]["points"]) == 2

    timeline = client.post(f"/api/v1/documents/{document_id}/timeline")
    assert timeline.status_code == 200
    assert timeline.json()["output"]["events"][0]["date"] == "2024-01-15"


def test_translate_and_convert_roundtrip(client: TestClient, ready_document: str) -> None:
    document_id = ready_document
    translated = client.post(
        f"/api/v1/documents/{document_id}/translate", json={"target_language": "German"}
    )
    assert translated.status_code == 200
    assert "[translated]" in translated.json()["output"]["markdown"]

    converted = client.post(
        f"/api/v1/documents/{document_id}/convert", json={"target_format": "html"}
    )
    assert converted.status_code == 200, converted.text
    download_url = converted.json()["download_url"]
    downloaded = client.get(download_url)
    assert downloaded.status_code == 200
    assert "Pricing Policy" in downloaded.text

    converted_docx = client.post(
        f"/api/v1/documents/{document_id}/convert", json={"target_format": "docx"}
    )
    assert converted_docx.status_code == 200
    docx_download = client.get(converted_docx.json()["download_url"])
    assert docx_download.status_code == 200
    assert docx_download.content[:2] == b"PK"  # DOCX is a zip archive

    # Keys are bound to the document: tampering is rejected.
    tampered = client.get(f"/api/v1/documents/{document_id}/download?key=exports/a/b/c/evil.md")
    assert tampered.status_code == 403


def test_capability_conflict_when_not_ready(client: TestClient) -> None:
    seed = client.seed  # type: ignore[attr-defined]
    session = seed["sync_sessions"]()
    try:
        document = Document(
            workspace_id=seed["workspace_id"],
            uploader_id=seed["user_id"],
            filename="raw.pdf",
            stored_path="x",
            content_type="application/pdf",
            size_bytes=10,
            status="parsing",
        )
        session.add(document)
        session.commit()
        document_id = document.id
    finally:
        session.close()
    response = client.post(f"/api/v1/documents/{document_id}/summarize", json={"style": "brief"})
    assert response.status_code == 409


# ---------------------------------------------------------------------------
# Reports export
# ---------------------------------------------------------------------------


def test_report_export_formats(client: TestClient, ready_document: str) -> None:
    workspace_id = client.seed["workspace_id"]  # type: ignore[attr-defined]
    created = client.post(
        f"/api/v1/workspaces/{workspace_id}/research", json={"question": "Cost of Pro?"}
    )
    run_id = created.json()["id"]
    client.post(f"/api/v1/research/{run_id}/resume", json={"action": "approve"})
    report = client.get(f"/api/v1/workspaces/{workspace_id}/reports").json()["items"][0]

    as_json = client.get(f"/api/v1/reports/{report['id']}/export?format=json")
    assert as_json.status_code == 200
    assert json.loads(as_json.text)["claims"]

    as_md = client.get(f"/api/v1/reports/{report['id']}/export?format=markdown")
    assert as_md.status_code == 200
    assert "29 USD" in as_md.text

    as_html = client.get(f"/api/v1/reports/{report['id']}/export?format=html")
    assert as_html.status_code == 200
    assert "<h1" in as_html.text

    as_docx = client.get(f"/api/v1/reports/{report['id']}/export?format=docx")
    assert as_docx.status_code == 200
    assert as_docx.content[:2] == b"PK"


# ---------------------------------------------------------------------------
# Access control
# ---------------------------------------------------------------------------


def test_run_access_denied_for_outsider(client: TestClient, ready_document: str) -> None:
    workspace_id = client.seed["workspace_id"]  # type: ignore[attr-defined]
    created = client.post(
        f"/api/v1/workspaces/{workspace_id}/research", json={"question": "Cost?"}
    )
    run_id = created.json()["id"]

    async def outsider() -> User:
        return User(id="outsider", email="out@x.test", full_name="Out Sider", is_active=True)

    client.app.dependency_overrides[get_current_user] = outsider  # type: ignore[union-attr]
    try:
        response = client.get(f"/api/v1/research/{run_id}")
        assert response.status_code == 403
    finally:
        # Restore the editor user for other tests sharing this client fixture.
        pass


# ---------------------------------------------------------------------------
# Selection-scoped research
# ---------------------------------------------------------------------------


def _create_research(client: TestClient, payload: dict[str, Any]):
    workspace_id = client.seed["workspace_id"]  # type: ignore[attr-defined]
    return client.post(f"/api/v1/workspaces/{workspace_id}/research", json=payload)


def test_research_run_with_document_selection(
    client: TestClient, ready_document: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = client.seed  # type: ignore[attr-defined]
    _make_ready_document(seed, filename="enterprise.md", text=ENTERPRISE_TEXT)

    captured: dict[str, Any] = {}
    import src.runner as core_runner

    def capturing_start_run(**kwargs: Any) -> dict[str, Any]:
        # The tempdir exists for the duration of start_run; snapshot its files.
        captured["files"] = sorted(os.listdir(kwargs["documents"][0]))
        return _fake_payload(kwargs["thread_id"], "waiting_review")

    monkeypatch.setattr(core_runner, "start_run", capturing_start_run)

    created = _create_research(
        client, {"question": "Cost of Pro?", "document_ids": [ready_document]}
    )
    assert created.status_code == 201, created.text
    run = created.json()
    assert run["document_selection"] == {
        "document_ids": [ready_document],
        "filenames": ["pricing.md"],
    }
    # The materialized corpus holds only the selected document.
    assert captured["files"] == [f"doc-{ready_document}.md"]

    # The selection is exposed on run detail and list responses too.
    detail = client.get(f"/api/v1/research/{run['id']}")
    assert detail.json()["document_selection"]["document_ids"] == [ready_document]
    history = client.get(f"/api/v1/workspaces/{seed['workspace_id']}/research")
    assert history.json()["items"][0]["document_selection"]["filenames"] == ["pricing.md"]


def test_research_run_without_selection_has_null_document_selection(
    client: TestClient, ready_document: str
) -> None:
    created = _create_research(client, {"question": "Cost of Pro?"})
    assert created.status_code == 201, created.text
    assert created.json()["document_selection"] is None


def test_research_selection_with_folder_ids(
    client: TestClient, ready_document: str
) -> None:
    seed = client.seed  # type: ignore[attr-defined]
    session = seed["sync_sessions"]()
    try:
        parent = Folder(workspace_id=seed["workspace_id"], parent_id=None, name="Policies")
        session.add(parent)
        session.flush()
        child = Folder(
            workspace_id=seed["workspace_id"], parent_id=parent.id, name="2026"
        )
        session.add(child)
        session.commit()
        child_id = child.id
        parent_id = parent.id
    finally:
        session.close()
    nested_doc = _make_ready_document(
        seed, filename="enterprise.md", text=ENTERPRISE_TEXT, folder_id=child_id
    )

    created = _create_research(
        client, {"question": "Cost of Pro?", "folder_ids": [parent_id]}
    )
    assert created.status_code == 201, created.text
    # The folder expands to its descendant folders' ready documents.
    assert created.json()["document_selection"] == {
        "document_ids": [nested_doc],
        "filenames": ["enterprise.md"],
    }


def test_research_selection_rejects_foreign_document(
    client: TestClient, ready_document: str
) -> None:
    seed = client.seed  # type: ignore[attr-defined]
    session = seed["sync_sessions"]()
    try:
        other = Workspace(org_id=seed["org_id"], name="Other", description="")
        session.add(other)
        session.flush()
        foreign = Document(
            workspace_id=other.id,
            uploader_id=seed["user_id"],
            filename="foreign.md",
            stored_path="x",
            status="ready",
        )
        session.add(foreign)
        session.commit()
        foreign_id = foreign.id
    finally:
        session.close()
    response = _create_research(
        client, {"question": "Cost of Pro?", "document_ids": [foreign_id]}
    )
    assert response.status_code == 400
    assert "not found in this workspace" in response.json()["detail"]


def test_research_selection_rejects_not_ready_document(client: TestClient) -> None:
    seed = client.seed  # type: ignore[attr-defined]
    session = seed["sync_sessions"]()
    try:
        document = Document(
            workspace_id=seed["workspace_id"],
            uploader_id=seed["user_id"],
            filename="raw.md",
            stored_path="x",
            status="parsing",
        )
        session.add(document)
        session.commit()
        document_id = document.id
    finally:
        session.close()
    response = _create_research(
        client, {"question": "Cost of Pro?", "document_ids": [document_id]}
    )
    assert response.status_code == 400
    assert "not ready" in response.json()["detail"]


def test_research_selection_rejects_empty_selection(client: TestClient) -> None:
    response = _create_research(client, {"question": "Cost of Pro?", "document_ids": []})
    assert response.status_code == 400
    assert "no ready documents in selection" in response.json()["detail"]


# ---------------------------------------------------------------------------
# Selection-scoped chat
# ---------------------------------------------------------------------------


def _stream_chat(client: TestClient, conversation_id: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    with client.stream(
        "POST", f"/api/v1/conversations/{conversation_id}/messages", json=payload
    ) as response:
        assert response.status_code == 200, response.text
        for line in response.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[len("data: ") :]))
    return events


def test_chat_scoped_to_conversation_documents(
    client: TestClient, ready_document: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = client.seed  # type: ignore[attr-defined]
    enterprise_doc = _make_ready_document(
        seed, filename="enterprise.md", text=ENTERPRISE_TEXT
    )

    # Spy on the fake Milvus: the document filter must reach the search call.
    recorded_filters: list[str] = []
    original_search = FakeMilvusClient.search

    def spy_search(self, collection_name, data, limit, output_fields=None, filter="", **kwargs):
        recorded_filters.append(filter)
        return original_search(
            self, collection_name, data, limit, output_fields=output_fields, filter=filter, **kwargs
        )

    monkeypatch.setattr(FakeMilvusClient, "search", spy_search)

    created = client.post(
        f"/api/v1/workspaces/{seed['workspace_id']}/conversations",
        json={"title": "Scoped", "document_ids": [enterprise_doc]},
    )
    assert created.status_code == 201, created.text
    assert created.json()["document_ids"] == [enterprise_doc]
    conversation_id = created.json()["id"]

    # The question matches the OTHER document's content, but the scope wins.
    events = _stream_chat(client, conversation_id, {"content": "What does Pro cost?"})
    citations_event = next(e for e in events if e["type"] == "citations")
    assert citations_event["citations"][0]["document_id"] == enterprise_doc
    assert any(
        f'document_id in ["{enterprise_doc}"]' == f for f in recorded_filters
    )


def test_chat_message_level_document_scope(
    client: TestClient, ready_document: str
) -> None:
    seed = client.seed  # type: ignore[attr-defined]
    enterprise_doc = _make_ready_document(
        seed, filename="enterprise.md", text=ENTERPRISE_TEXT
    )
    created = client.post(
        f"/api/v1/workspaces/{seed['workspace_id']}/conversations",
        json={"title": "Per-message scope"},
    )
    conversation_id = created.json()["id"]
    assert created.json()["document_ids"] is None

    events = _stream_chat(
        client,
        conversation_id,
        {"content": "What does Pro cost?", "document_ids": [ready_document]},
    )
    citations_event = next(e for e in events if e["type"] == "citations")
    assert citations_event["citations"][0]["document_id"] == ready_document


def test_chat_scope_rejects_foreign_document(
    client: TestClient, ready_document: str
) -> None:
    seed = client.seed  # type: ignore[attr-defined]
    session = seed["sync_sessions"]()
    try:
        other = Workspace(org_id=seed["org_id"], name="Other", description="")
        session.add(other)
        session.flush()
        foreign = Document(
            workspace_id=other.id,
            uploader_id=seed["user_id"],
            filename="foreign.md",
            stored_path="x",
            status="ready",
        )
        session.add(foreign)
        session.commit()
        foreign_id = foreign.id
    finally:
        session.close()

    bad_conversation = client.post(
        f"/api/v1/workspaces/{seed['workspace_id']}/conversations",
        json={"title": "Bad", "document_ids": [foreign_id]},
    )
    assert bad_conversation.status_code == 400

    created = client.post(
        f"/api/v1/workspaces/{seed['workspace_id']}/conversations", json={"title": "Ok"}
    )
    conversation_id = created.json()["id"]
    response = client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"content": "Hi", "document_ids": [foreign_id]},
    )
    assert response.status_code == 400
