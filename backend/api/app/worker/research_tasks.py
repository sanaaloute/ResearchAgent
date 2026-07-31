"""Celery tasks for deep-research runs (queue: ``research``).

Each task drives the LangGraph graph via ``src.runner`` and mirrors the
outcome onto the ``research_runs`` row. Failures never propagate past the
task boundary — they are recorded as ``failed`` with the error and trace.
"""
from __future__ import annotations

from typing import Any

import structlog

from app.core.usage import record_usage_sync
from app.models.research import ResearchRun
from app.models.user import User
from app.models.workspace import Workspace
from app.services.events import publish_run_event
from app.services.index_snapshots import RedisIndexSnapshotStore
from app.services.llm_factory import build_llm_for_user, token_usage_of
from app.services.research_service import (
    apply_payload_to_run,
    materialize_workspace_corpus,
    upsert_report,
)
from app.worker.celery_app import celery_app
from app.worker.db import get_sync_session

logger = structlog.get_logger(__name__)


def _node_event_publisher(run_id: str) -> Any:
    """Callback for core run events → Redis ``run:<run_id>`` channel.

    Node lifecycle events arrive as ``{"node": ..., "status": ..., "ts": ...}``
    (published as ``type="node"``); streaming report tokens arrive as
    ``{"type": "report_token", "ts": ..., "text": ...}`` and keep their type.
    """

    def publish(event: dict) -> None:
        event = dict(event)
        event_type = event.pop("type", "node")
        publish_run_event(run_id, event_type, **event)

    return publish


def _load_run_context(session, run_id: str) -> tuple[ResearchRun, User | None, Workspace] | None:
    run = session.get(ResearchRun, run_id)
    if run is None:
        logger.error("research_missing_run", run_id=run_id)
        return None
    user = session.get(User, run.user_id)
    workspace = session.get(Workspace, run.workspace_id)
    if workspace is None:
        run.status = "failed"
        run.error = "workspace not found"
        session.commit()
        return None
    return run, user, workspace


def _finish_tokens(session, run: ResearchRun, workspace: Workspace, llm) -> None:
    """Record accumulated token usage on the run row and in usage_records."""
    usage = token_usage_of(llm)
    run.token_usage = usage
    total = int(usage["total_tokens"])
    if total > 0:
        record_usage_sync(
            session,
            org_id=workspace.org_id,
            user_id=run.user_id,
            kind="tokens_monthly",
            amount=total,
            extra={**usage, "run_id": run.id},
        )


@celery_app.task(bind=True, name="app.worker.research_tasks.run_research")
def run_research(self: Any, run_id: str) -> dict[str, Any]:
    """Start a research run; executes until human-review interrupt or terminal."""
    session = get_sync_session()
    try:
        context = _load_run_context(session, run_id)
        if context is None:
            return {"run_id": run_id, "status": "failed", "error": "run not found"}
        run, user, workspace = context

        run.status = "running"
        session.commit()
        publish_run_event(run.id, "status", status="running")

        try:
            core_settings, llm = build_llm_for_user(user)
            selection_ids: list[str] | None = None
            if run.document_selection is not None:
                selection_ids = list(run.document_selection.get("document_ids") or [])
            tmpdir, documents_input, doc_count, index_namespace = (
                materialize_workspace_corpus(
                    session, run.workspace_id, document_ids=selection_ids
                )
            )
            if doc_count == 0 and not run.use_internet:
                raise RuntimeError(
                    "no ready documents in selection; upload documents or enable internet research"
                    if selection_ids is not None
                    else "workspace has no ready documents; upload documents or enable internet research"
                )
            with tmpdir:
                from src.runner import start_run

                payload = start_run(
                    question=run.question,
                    documents=documents_input,
                    thread_id=run.thread_id,
                    settings=core_settings,
                    use_internet=run.use_internet,
                    llm=llm,
                    workspace_id=run.workspace_id,
                    namespace=index_namespace,
                    on_event=_node_event_publisher(run.id),
                    snapshot_store=RedisIndexSnapshotStore.from_settings(),
                )
            apply_payload_to_run(run, payload)
            _finish_tokens(session, run, workspace, llm)
            upsert_report(session, run)
            session.commit()
        except Exception as exc:  # noqa: BLE001 — recorded, never raised
            session.rollback()
            session.refresh(run)
            run.status = "failed"
            run.error = f"{type(exc).__name__}: {exc}"
            session.commit()
            logger.error("research_run_failed", run_id=run.id, error=run.error)

        publish_run_event(run.id, "status", status=run.status)
        publish_run_event(run.id, "done", status=run.status)
        logger.info("research_run_finished", run_id=run.id, status=run.status)
        return {"run_id": run.id, "status": run.status, "error": run.error}
    finally:
        session.close()


@celery_app.task(bind=True, name="app.worker.research_tasks.resume_research")
def resume_research(
    self: Any, run_id: str, action: str, feedback: str = ""
) -> dict[str, Any]:
    """Resume a run paused at human review (approve / reject+feedback)."""
    session = get_sync_session()
    try:
        context = _load_run_context(session, run_id)
        if context is None:
            return {"run_id": run_id, "status": "failed", "error": "run not found"}
        run, user, workspace = context
        if run.status != "awaiting_review":
            return {"run_id": run_id, "status": run.status, "error": "run is not awaiting review"}

        run.status = "running"
        session.commit()
        publish_run_event(run.id, "status", status="running", action=action)

        try:
            core_settings, llm = build_llm_for_user(user)
            from src.runner import resume_run

            payload = resume_run(
                run.thread_id,
                action,
                feedback,
                settings=core_settings,
                llm=llm,
                workspace_id=run.workspace_id,
                on_event=_node_event_publisher(run.id),
            )
            apply_payload_to_run(run, payload)
            _finish_tokens(session, run, workspace, llm)
            upsert_report(session, run)
            session.commit()
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            session.refresh(run)
            run.status = "failed"
            run.error = f"{type(exc).__name__}: {exc}"
            session.commit()
            logger.error("research_resume_failed", run_id=run.id, error=run.error)

        publish_run_event(run.id, "status", status=run.status)
        publish_run_event(run.id, "done", status=run.status)
        logger.info("research_resume_finished", run_id=run.id, status=run.status)
        return {"run_id": run.id, "status": run.status, "error": run.error}
    finally:
        session.close()
