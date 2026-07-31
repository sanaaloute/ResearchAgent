"""Shared fixtures for ingestion / documents-API tests.

Wires the whole pipeline to hermetic test doubles:
- sqlite (sync + async on the same file) instead of postgres
- local storage + local index dir under ``tmp_path``
- an in-memory fake Milvus client (no server)
- deterministic hash-based fake embeddings (no network)
- Celery eager execution (``task_always_eager``)
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Iterator

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db.base import Base
from app.models.organization import Organization
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember

FAKE_EMBEDDING_DIM = 16


def fake_embed_texts(texts: list[str], **kwargs) -> list[list[float]]:
    """Deterministic bag-of-words-ish vectors: no network, stable results."""
    vectors: list[list[float]] = []
    for text in texts:
        vec = [0.0] * FAKE_EMBEDDING_DIM
        for token in text.lower().split():
            digest = hashlib.sha256(token.encode()).digest()
            vec[digest[0] % FAKE_EMBEDDING_DIM] += 1.0
        vectors.append(vec)
    return vectors


def fake_embed_query(query: str, **kwargs) -> list[float]:
    return fake_embed_texts([query])[0]


@pytest.fixture
def pipeline_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict]:
    """Hermetic environment for the ingestion pipeline (no external services)."""
    settings = get_settings()
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "index_dir", str(tmp_path / "indexes"))
    monkeypatch.setattr(settings, "clamav_host", "")

    db_path = tmp_path / "pipeline.db"
    sync_engine: Engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(sync_engine)
    sync_sessions = sessionmaker(sync_engine, class_=Session, expire_on_commit=False)

    # Worker tasks use our sync engine.
    monkeypatch.setattr(
        "app.worker.tasks.get_sync_session", lambda: sync_sessions()
    )
    # Serve an in-memory fake Milvus client and fake the embeddings.
    from fakes import FakeMilvusClient

    milvus = FakeMilvusClient()
    monkeypatch.setattr("app.services.indexing._connect_milvus", lambda: milvus)
    monkeypatch.setattr("app.services.indexing.embed_texts", fake_embed_texts)
    monkeypatch.setattr("app.services.indexing.embed_query", fake_embed_query)

    # Celery eager: .delay() runs inline; eager task results are stored in a
    # fakeredis-backed result backend (no real redis needed in tests).
    import fakeredis
    from celery.backends.redis import RedisBackend

    from app.worker.celery_app import celery_app

    fake_redis = fakeredis.FakeRedis()
    monkeypatch.setattr(RedisBackend, "client", property(lambda self: fake_redis))
    monkeypatch.setattr(celery_app.conf, "task_always_eager", True)

    yield {
        "sync_engine": sync_engine,
        "sync_sessions": sync_sessions,
        "db_path": db_path,
        "tmp_path": tmp_path,
    }
    sync_engine.dispose()


@pytest.fixture
def seeded(pipeline_env: dict) -> dict:
    """An org + workspace + user (+ workspace editor membership) in the DB."""
    session: Session = pipeline_env["sync_sessions"]()
    try:
        org = Organization(name="Acme", slug="acme-test")
        user = User(email="editor@acme.test", full_name="Ed Itor", is_active=True)
        session.add_all([org, user])
        session.flush()
        workspace = Workspace(org_id=org.id, name="Research", description="")
        session.add(workspace)
        session.flush()
        session.add(
            WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="editor")
        )
        session.commit()
        return {
            **pipeline_env,
            "org_id": org.id,
            "workspace_id": workspace.id,
            "user_id": user.id,
        }
    finally:
        session.close()
