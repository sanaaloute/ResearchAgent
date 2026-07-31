"""Persistent checkpointer factory.

Default backend is PostgreSQL (spec requirement; survives process exit,
resumable by thread_id).  `sqlite` is an explicit opt-in for machines without
Docker — it is equally persistent on disk.  MemorySaver is never used.

Both savers use a JsonPlusSerializer with pickle_fallback and an explicit
msgpack allowlist for ``src.state.models`` so that custom Enum/Pydantic types
round-trip cleanly through checkpoints without deserialization warnings.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Iterator

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from ..config import Settings
from ..logging_config import get_logger
from ..state.models import (
    BranchResult,
    Chunk,
    Claim,
    ClaimType,
    Citation,
    DocKind,
    Document,
    GraphState,
    HumanFeedback,
    SectionSpan,
    SourceFailure,
    SubTask,
    TraceEntry,
)

_STATE_MODELS = [
    DocKind,
    SectionSpan,
    Document,
    SourceFailure,
    Chunk,
    SubTask,
    ClaimType,
    Citation,
    Claim,
    BranchResult,
    HumanFeedback,
    TraceEntry,
    GraphState,
]

log = get_logger("storage.checkpointer")


class CheckpointerError(RuntimeError):
    pass


def _serde() -> JsonPlusSerializer:
    return JsonPlusSerializer(
        pickle_fallback=True,
        allowed_msgpack_modules=_STATE_MODELS,
    )


@contextmanager
def open_checkpointer(settings: Settings) -> Iterator[BaseCheckpointSaver]:
    if settings.checkpointer_backend == "postgres":
        try:
            import psycopg
            from langgraph.checkpoint.postgres import PostgresSaver
        except ImportError as exc:
            raise CheckpointerError(
                "langgraph-checkpoint-postgres / psycopg is not installed"
            ) from exc
        conn = None
        try:
            conn = psycopg.Connection.connect(
                settings.postgres_uri, autocommit=True, prepare_threshold=0
            )
            saver = PostgresSaver(conn, serde=_serde())
            saver.setup()  # idempotent schema creation
            log.info("checkpointer.postgres_ready")
            yield saver
        except CheckpointerError:
            raise
        except Exception as exc:
            raise CheckpointerError(
                f"cannot connect to PostgreSQL "
                f"({settings.postgres_uri.split('@')[-1]}): {exc}. "
                "Start it with `docker compose up -d postgres` or set "
                "CHECKPOINTER_BACKEND=sqlite for local dev."
            ) from exc
        finally:
            if conn is not None:
                conn.close()
    else:
        from langgraph.checkpoint.sqlite import SqliteSaver

        path = settings.abs_sqlite_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), check_same_thread=False)
        try:
            log.info("checkpointer.sqlite_ready", path=str(path))
            yield SqliteSaver(conn, serde=_serde())
        finally:
            conn.close()
