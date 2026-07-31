"""Research-run endpoints: create, poll, resume (human review), trace, SSE events."""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app.config import get_settings
from app.core.audit import record_audit
from app.core.permissions import has_org_role, has_workspace_role
from app.core.usage import check_quota, record_usage
from app.db.session import async_session_factory, get_db
from app.deps import get_current_user, require_workspace_role
from app.models.organization import Membership
from app.models.document import Document
from app.models.folder import Folder
from app.models.research import ResearchRun
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.rate_limit import limiter
from app.schemas.common import Page, PageParams
from app.schemas.research import (
    ResearchCreate,
    ResearchResume,
    ResearchRunOut,
    ResearchTraceOut,
)
from app.services.events import run_channel

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["research"])

_TERMINAL_STATUSES = {"awaiting_review", "completed", "partial", "failed"}


async def _expand_folder_ids(
    db: AsyncSession, workspace_id: str, folder_ids: list[str]
) -> set[str]:
    """Return ``folder_ids`` plus all descendant folder ids (iterative BFS)."""
    all_ids: set[str] = set()
    frontier = list(dict.fromkeys(folder_ids))
    while frontier:
        rows = (
            await db.execute(
                select(Folder).where(
                    Folder.id.in_(frontier), Folder.workspace_id == workspace_id
                )
            )
        ).scalars().all()
        found = {folder.id for folder in rows}
        missing = [folder_id for folder_id in frontier if folder_id not in found]
        if missing:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail=f"folder {missing[0]} not found in this workspace",
            )
        all_ids.update(found)
        frontier = [
            folder.id
            for folder in (
                await db.execute(
                    select(Folder).where(
                        Folder.parent_id.in_(list(found)),
                        Folder.workspace_id == workspace_id,
                    )
                )
            ).scalars().all()
            if folder.id not in all_ids
        ]
    return all_ids


async def _resolve_document_selection(
    db: AsyncSession,
    workspace_id: str,
    document_ids: list[str] | None,
    folder_ids: list[str] | None,
) -> dict:
    """Validate a run's document selection and build its stored snapshot.

    Mirrors ``services.research_service._select_documents`` for the async
    API path: explicit documents must belong to the workspace and be READY,
    folder ids expand to their descendant folders' READY documents.
    """
    selected: dict[str, str] = {}  # document_id -> filename, insertion-ordered
    if document_ids:
        rows = (
            await db.execute(select(Document).where(Document.id.in_(document_ids)))
        ).scalars().all()
        by_id = {document.id: document for document in rows}
        for document_id in document_ids:
            document = by_id.get(document_id)
            if document is None or document.workspace_id != workspace_id:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    detail=f"document {document_id} not found in this workspace",
                )
            if document.status != "ready":
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    detail=f"document {document_id} is not ready (status: {document.status})",
                )
            selected[document_id] = document.filename
    if folder_ids:
        folder_id_set = await _expand_folder_ids(db, workspace_id, folder_ids)
        folder_docs = (
            await db.execute(
                select(Document).where(
                    Document.folder_id.in_(list(folder_id_set)),
                    Document.workspace_id == workspace_id,
                    Document.status == "ready",
                    Document.parsed_text_path.is_not(None),
                )
            )
        ).scalars().all()
        for document in folder_docs:
            selected.setdefault(document.id, document.filename)
    if not selected:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail="no ready documents in selection"
        )
    return {"document_ids": list(selected), "filenames": list(selected.values())}


def require_run_role(min_role: str) -> Callable[..., Awaitable[ResearchRun]]:
    """Dependency factory: load ``{run_id}`` and require a workspace role.

    Mirrors ``deps.require_workspace_role`` for routes addressed by run id
    (the workspace is resolved through the row).
    """

    async def dependency(
        run_id: str,
        db: AsyncSession = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> ResearchRun:
        run = await db.get(ResearchRun, run_id)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="research run not found")
        if user.is_superadmin:
            return run
        membership = await db.get(
            WorkspaceMember, {"workspace_id": run.workspace_id, "user_id": user.id}
        )
        if membership is not None:
            role = membership.role
        else:
            workspace = await db.get(Workspace, run.workspace_id)
            org_role = None
            if workspace is not None:
                org_membership = await db.get(
                    Membership, {"user_id": user.id, "org_id": workspace.org_id}
                )
                org_role = org_membership.role if org_membership else None
            if org_role is None:
                raise HTTPException(status.HTTP_403_FORBIDDEN, detail="no access to this run")
            role = "owner" if has_org_role(org_role, "admin") else "viewer"
        if not has_workspace_role(role, min_role):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, detail=f"requires workspace role {min_role!r}"
            )
        return run

    return dependency


@router.post(
    "/workspaces/{workspace_id}/research",
    response_model=ResearchRunOut,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("20/minute")
async def create_research_run(
    workspace_id: str,
    body: ResearchCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    context=Depends(require_workspace_role("editor")),
) -> ResearchRun:
    from app.worker.research_tasks import run_research

    org_id = context.workspace.org_id
    await check_quota(db, org_id, "research_runs_monthly")
    await check_quota(db, org_id, "tokens_monthly")
    document_selection = None
    if body.document_ids is not None or body.folder_ids is not None:
        document_selection = await _resolve_document_selection(
            db, workspace_id, body.document_ids, body.folder_ids
        )
    run = ResearchRun(
        workspace_id=workspace_id,
        user_id=user.id,
        question=body.question,
        use_internet=body.use_internet,
        status="pending",
        thread_id="",
        document_selection=document_selection,
    )
    db.add(run)
    await db.flush()
    run.thread_id = run.id
    await record_usage(db, org_id=org_id, user_id=user.id, kind="research_runs_monthly")
    await record_audit(
        db, org_id=org_id, user_id=user.id, action="research.create",
        resource_type="research_run", resource_id=run.id,
        extra={"question": body.question[:200], "use_internet": body.use_internet},
    )
    await db.commit()
    run_research.delay(run.id)
    await db.refresh(run)  # eager workers update the row inline
    logger.info("research_run_created", run_id=run.id, workspace_id=workspace_id)
    return run


@router.get("/workspaces/{workspace_id}/research", response_model=Page[ResearchRunOut])
async def list_research_runs(
    workspace_id: str,
    page: PageParams = Depends(),
    db: AsyncSession = Depends(get_db),
    context=Depends(require_workspace_role("viewer")),
) -> Page[ResearchRunOut]:
    base = select(ResearchRun).where(ResearchRun.workspace_id == workspace_id)
    total = await db.scalar(select(func.count()).select_from(base.subquery()))
    runs = (
        await db.scalars(
            base.order_by(ResearchRun.created_at.desc()).limit(page.limit).offset(page.offset)
        )
    ).all()
    return Page[ResearchRunOut](
        items=[ResearchRunOut.model_validate(r) for r in runs], total=int(total or 0)
    )


@router.get("/research/{run_id}", response_model=ResearchRunOut)
async def get_research_run(run: ResearchRun = Depends(require_run_role("viewer"))) -> ResearchRun:
    return run


@router.get("/research/{run_id}/trace", response_model=ResearchTraceOut)
async def get_research_trace(
    run: ResearchRun = Depends(require_run_role("viewer")),
) -> ResearchTraceOut:
    return ResearchTraceOut(run_id=run.id, status=run.status, trace=run.trace or {})


@router.post("/research/{run_id}/resume", response_model=ResearchRunOut)
@limiter.limit("20/minute")
async def resume_research_run(
    body: ResearchResume,
    request: Request,
    run: ResearchRun = Depends(require_run_role("editor")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ResearchRun:
    if run.status != "awaiting_review":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"run is {run.status}, not awaiting review",
        )
    from app.worker.research_tasks import resume_research

    await record_audit(
        db, org_id=None, user_id=user.id, action=f"research.{body.action}",
        resource_type="research_run", resource_id=run.id,
        extra={"feedback": body.feedback[:200]},
    )
    await db.commit()
    resume_research.delay(run.id, body.action, body.feedback)
    await db.refresh(run)  # eager workers update the row inline
    return run


@router.get("/research/{run_id}/events")
async def research_run_events(
    run: ResearchRun = Depends(require_run_role("viewer")),
) -> EventSourceResponse:
    """SSE stream of run progress: Redis pub/sub with a DB-polling fallback."""
    settings = get_settings()
    run_id = run.id

    async def stream() -> AsyncIterator[dict]:
        pubsub = None
        client = None
        try:
            import redis.asyncio as aioredis

            client = aioredis.from_url(settings.redis_url, socket_timeout=2)
            pubsub = client.pubsub()
            await pubsub.subscribe(run_channel(run_id))
        except Exception as exc:  # noqa: BLE001 — fall back to polling
            logger.warning("sse_redis_unavailable", error=str(exc))
            pubsub = None

        last_status = None
        try:
            while True:
                if pubsub is not None:
                    try:
                        message = await pubsub.get_message(
                            ignore_subscribe_messages=True, timeout=1.0
                        )
                    except Exception:  # noqa: BLE001
                        message = None
                    if message and message.get("data"):
                        data = message["data"]
                        if isinstance(data, bytes):
                            data = data.decode("utf-8")
                        try:
                            event = json.loads(data)
                        except ValueError:
                            event = {"type": "message", "data": data}
                        yield {
                            "event": str(event.get("type", "message")),
                            "data": json.dumps(event, ensure_ascii=False),
                        }
                        if event.get("type") == "done":
                            return
                else:
                    await asyncio.sleep(2)

                # Authoritative status check (also the polling fallback).
                async with async_session_factory() as poll_db:
                    current = await poll_db.get(ResearchRun, run_id)
                if current is None:
                    return
                if current.status != last_status:
                    last_status = current.status
                    yield {
                        "event": "status",
                        "data": json.dumps(
                            {"type": "status", "status": current.status},
                            ensure_ascii=False,
                        ),
                    }
                if current.status in _TERMINAL_STATUSES and pubsub is None:
                    yield {
                        "event": "done",
                        "data": json.dumps(
                            {"type": "done", "status": current.status}, ensure_ascii=False
                        ),
                    }
                    return
        finally:
            if pubsub is not None:
                await pubsub.unsubscribe(run_channel(run_id))
            if client is not None:
                await client.aclose()

    return EventSourceResponse(stream())
