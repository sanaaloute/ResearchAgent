"""Chat endpoints: conversations and streaming cited answers (SSE)."""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app.config import get_settings
from app.core.permissions import has_org_role, has_workspace_role
from app.core.usage import record_usage
from app.db.session import async_session_factory, get_db
from app.deps import get_current_user, require_workspace_role
from app.models.conversation import Conversation, Message
from app.models.document import Document
from app.models.organization import Membership
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.rate_limit import limiter
from app.schemas.chat import (
    ConversationCreate,
    ConversationDetailOut,
    ConversationOut,
    MessageCreate,
    MessageOut,
)
from app.schemas.common import Page, PageParams
from app.services.chat_service import ChatStreamEvent, answer_question_stream

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["chat"])


def require_conversation_role(min_role: str) -> Callable[..., Awaitable[Conversation]]:
    """Dependency factory: load ``{conversation_id}`` and check access.

    Conversations are private to their creator; workspace owners (and org
    admins/owners, superadmins) may access all conversations in the workspace.
    """

    async def dependency(
        conversation_id: str,
        db: AsyncSession = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> Conversation:
        conversation = await db.get(Conversation, conversation_id)
        if conversation is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="conversation not found")
        if user.is_superadmin or conversation.user_id == user.id:
            return conversation
        membership = await db.get(
            WorkspaceMember, {"workspace_id": conversation.workspace_id, "user_id": user.id}
        )
        role: str | None = membership.role if membership else None
        if role is None:
            workspace = await db.get(Workspace, conversation.workspace_id)
            org_role = None
            if workspace is not None:
                org_membership = await db.get(
                    Membership, {"user_id": user.id, "org_id": workspace.org_id}
                )
                org_role = org_membership.role if org_membership else None
            role = "owner" if org_role and has_org_role(org_role, "admin") else None
        if role is None or not has_workspace_role(role, "owner"):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="no access to this conversation")
        return conversation

    return dependency


async def _validate_document_ids(
    db: AsyncSession, workspace_id: str, document_ids: list[str]
) -> None:
    """400 when any scoped document does not belong to the workspace."""
    rows = (
        await db.execute(
            select(Document.id).where(
                Document.id.in_(document_ids), Document.workspace_id == workspace_id
            )
        )
    ).scalars().all()
    found = set(rows)
    for document_id in document_ids:
        if document_id not in found:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail=f"document {document_id} not found in this workspace",
            )


@router.post(
    "/workspaces/{workspace_id}/conversations",
    response_model=ConversationOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_conversation(
    workspace_id: str,
    body: ConversationCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    context=Depends(require_workspace_role("editor")),
) -> Conversation:
    if body.document_ids is not None:
        await _validate_document_ids(db, workspace_id, body.document_ids)
    conversation = Conversation(
        workspace_id=workspace_id,
        user_id=user.id,
        title=body.title,
        document_ids=body.document_ids,
    )
    db.add(conversation)
    await db.commit()
    return conversation


@router.get("/workspaces/{workspace_id}/conversations", response_model=Page[ConversationOut])
async def list_conversations(
    workspace_id: str,
    page: PageParams = Depends(),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    context=Depends(require_workspace_role("viewer")),
) -> Page[ConversationOut]:
    # Users see their own conversations; workspace owners see all.
    base = select(Conversation).where(Conversation.workspace_id == workspace_id)
    if context.role != "owner" and not user.is_superadmin:
        base = base.where(Conversation.user_id == user.id)
    total = await db.scalar(select(func.count()).select_from(base.subquery()))
    conversations = (
        await db.scalars(
            base.order_by(Conversation.updated_at.desc()).limit(page.limit).offset(page.offset)
        )
    ).all()
    return Page[ConversationOut](
        items=[ConversationOut.model_validate(c) for c in conversations],
        total=int(total or 0),
    )


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailOut)
async def get_conversation(
    conversation: Conversation = Depends(require_conversation_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> ConversationDetailOut:
    messages = (
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at)
        )
    ).all()
    base = ConversationOut.model_validate(conversation).model_dump()
    return ConversationDetailOut(
        **base, messages=[MessageOut.model_validate(m) for m in messages]
    )


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation: Conversation = Depends(require_conversation_role("editor")),
    db: AsyncSession = Depends(get_db),
) -> None:
    await db.delete(conversation)
    await db.commit()


@router.post("/conversations/{conversation_id}/messages")
@limiter.limit("30/minute")
async def post_message(
    conversation_id: str,
    body: MessageCreate,
    request: Request,
    conversation: Conversation = Depends(require_conversation_role("editor")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EventSourceResponse:
    """Ask a question; stream the cited answer as SSE events."""
    settings = get_settings()

    # Retrieval scope: an explicit per-message list overrides the
    # conversation's stored scope; both unset = whole workspace.
    document_ids = (
        body.document_ids
        if body.document_ids is not None
        else conversation.document_ids
    )
    if body.document_ids is not None:
        await _validate_document_ids(db, conversation.workspace_id, body.document_ids)

    user_message = Message(
        conversation_id=conversation.id, role="user", content=body.content
    )
    db.add(user_message)
    history = (
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at)
        )
    ).all()
    await db.commit()

    workspace_id = conversation.workspace_id
    workspace = await db.get(Workspace, workspace_id)
    org_id = workspace.org_id if workspace else None
    conversation_id_str = conversation.id

    async def stream() -> AsyncIterator[dict]:
        # Bridge the sync LLM generator into async: a worker thread pushes
        # ("token"|"final"|"error", payload) items onto an asyncio queue and
        # finishes with a ("end", None) sentinel.
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, ChatStreamEvent | Exception | None]] = asyncio.Queue()

        def produce() -> None:
            try:
                for event in answer_question_stream(
                    user,
                    workspace_id,
                    body.content,
                    list(history),
                    top_k=6,
                    context_messages=settings.chat_context_messages,
                    document_ids=document_ids,
                ):
                    loop.call_soon_threadsafe(queue.put_nowait, (event.type, event))
            except Exception as exc:  # noqa: BLE001 — surfaced as SSE error below
                loop.call_soon_threadsafe(queue.put_nowait, ("error", exc))
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, ("end", None))

        worker = asyncio.create_task(asyncio.to_thread(produce))
        final: ChatStreamEvent | None = None
        while True:
            kind, payload = await queue.get()
            if kind == "token":
                token = cast(ChatStreamEvent, payload)
                yield {
                    "event": "token",
                    "data": json.dumps(
                        {"type": "token", "text": token.text}, ensure_ascii=False
                    ),
                }
            elif kind == "final":
                final = cast(ChatStreamEvent, payload)
            elif kind == "error":
                logger.error("chat_answer_failed", error=str(payload))
                yield {
                    "event": "error",
                    "data": json.dumps(
                        {"type": "error", "detail": str(payload)[:300]}
                    ),
                }
                await worker
                return
            else:  # "end" sentinel — generator finished
                break
        await worker

        if final is None:
            logger.error("chat_answer_failed", error="stream ended without a final event")
            yield {
                "event": "error",
                "data": json.dumps({"type": "error", "detail": "answer stream failed"}),
            }
            return

        yield {
            "event": "citations",
            "data": json.dumps(
                {"type": "citations", "citations": final.citations}, ensure_ascii=False
            ),
        }

        async with async_session_factory() as write_db:
            assistant = Message(
                conversation_id=conversation_id_str,
                role="assistant",
                content=final.answer,
                citations=final.citations,
            )
            write_db.add(assistant)
            total = int(final.token_usage.get("total_tokens", 0))
            if total > 0:
                await record_usage(
                    write_db,
                    org_id=org_id,
                    user_id=user.id,
                    kind="tokens_monthly",
                    amount=total,
                    extra={**final.token_usage, "conversation_id": conversation_id_str},
                )
            await write_db.commit()
            message_id = assistant.id
        yield {
            "event": "done",
            "data": json.dumps({"type": "done", "message_id": message_id}),
        }

    return EventSourceResponse(stream())
