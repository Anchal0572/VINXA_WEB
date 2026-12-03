from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import AsyncGenerator
from typing import Any

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import get_current_user
from app.db.session import get_db
from app.models.communication import ChatMessage, ChatSession
from app.models.meeting import Meeting
from app.models.user import User
from app.schemas.chat import (
    ChatMessageCreate,
    ChatMessageRead,
    ChatSessionCreate,
    ChatSessionDetail,
    ChatSessionRead,
    SearchHit,
    SearchResponse,
)
from app.services.commitments import (
    answer_commitment_chat_question,
    is_commitment_chat_question,
)
from app.services.rag.generator import (
    GeneratedAnswer,
    generate_rag_answer,
    stream_answer_tokens,
)
from app.services.rag.retriever import retrieve_context
from app.services.rag.timeline import (
    answer_cross_meeting_timeline,
    is_timeline_or_comparison_question,
)

router = APIRouter(tags=["chat-and-search"])
logger = get_logger(__name__)


async def _get_cached_answer(cache_key: str) -> GeneratedAnswer | None:
    try:
        client = aioredis.Redis.from_url(get_settings().REDIS_URL, decode_responses=True)
        try:
            raw = await client.get(cache_key)
            if raw:
                return GeneratedAnswer.model_validate_json(raw)
        finally:
            await client.aclose()
    except Exception as exc:
        logger.debug("Redis cache get skipped: %s", exc)
    return None


async def _set_cached_answer(cache_key: str, answer: GeneratedAnswer, ttl_sec: int = 300) -> None:
    try:
        client = aioredis.Redis.from_url(get_settings().REDIS_URL, decode_responses=True)
        try:
            await client.set(cache_key, answer.model_dump_json(), ex=ttl_sec)
        finally:
            await client.aclose()
    except Exception as exc:
        logger.debug("Redis cache set skipped: %s", exc)


@router.post(
    "/api/chat/sessions",
    response_model=ChatSessionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_chat_session_endpoint(
    payload: ChatSessionCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatSessionRead:
    """Create a new RAG chat session scoped to the current user's meetings."""
    if payload.meeting_ids:
        owned_count = len(
            list(
                db.scalars(
                    select(Meeting.id).where(
                        Meeting.id.in_(payload.meeting_ids),
                        Meeting.owner_id == current_user.id,
                    )
                ).all()
            )
        )
        if owned_count != len(set(payload.meeting_ids)):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more selected meetings were not found.",
            )

    session = ChatSession(
        user_id=current_user.id,
        title=payload.title,
        scope=payload.scope,
        meeting_ids=payload.meeting_ids,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return ChatSessionRead.model_validate(session)


@router.get("/api/chat/sessions", response_model=list[ChatSessionRead])
def list_chat_sessions_endpoint(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ChatSessionRead]:
    """List recent RAG chat sessions owned by the current user with pagination."""
    rows = list(
        db.scalars(
            select(ChatSession)
            .where(ChatSession.user_id == current_user.id)
            .order_by(ChatSession.updated_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return [ChatSessionRead.model_validate(r) for r in rows]


@router.get("/api/chat/sessions/{session_id}", response_model=ChatSessionDetail)
def get_chat_session_endpoint(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatSessionDetail:
    """Return a chat session owned by the current user and its message history."""
    session = db.scalar(
        select(ChatSession).where(
            ChatSession.id == session_id,
            ChatSession.user_id == current_user.id,
        )
    )
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found.")

    messages = list(
        db.scalars(
            select(ChatMessage)
            .where(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.created_at.asc())
        ).all()
    )
    detail = ChatSessionDetail.model_validate(session)
    detail.messages = [ChatMessageRead.model_validate(m) for m in messages]
    return detail


@router.post("/api/chat/sessions/{session_id}/messages")
async def send_chat_message_endpoint(
    session_id: uuid.UUID,
    payload: ChatMessageCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Ask a question in a user's chat session and stream the cited answer via SSE."""
    session = db.scalar(
        select(ChatSession).where(
            ChatSession.id == session_id,
            ChatSession.user_id == current_user.id,
        )
    )
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found.")

    question = payload.content.strip()
    if not question:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Message content cannot be empty.",
        )

    history_rows = list(
        db.scalars(
            select(ChatMessage)
            .where(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.created_at.asc())
        ).all()
    )
    history = [{"role": m.role, "content": m.content} for m in history_rows]

    user_msg = ChatMessage(session_id=session.id, role="user", content=question)
    db.add(user_msg)
    db.commit()

    q_hash = hashlib.sha256(question.lower().encode("utf-8")).hexdigest()[:16]
    cache_key = f"vinxa:chat:{session.id}:{q_hash}"
    generated = await _get_cached_answer(cache_key)
    cache_hit = generated is not None

    if generated is None:
        if is_commitment_chat_question(question):
            generated = answer_commitment_chat_question(
                db=db,
                owner_id=current_user.id,
                question=question,
            )
        elif is_timeline_or_comparison_question(question):
            generated = await answer_cross_meeting_timeline(
                db=db,
                question=question,
                meeting_ids=list(session.meeting_ids) if session.meeting_ids else None,
                owner_id=current_user.id,
            )
        else:
            retrieval = await retrieve_context(
                db=db,
                question=question,
                scope=session.scope,
                meeting_ids=list(session.meeting_ids),
                history=history,
                owner_id=current_user.id,
            )
            generated = await generate_rag_answer(
                question=question,
                retrieval=retrieval,
                output_language=current_user.output_language,
            )
        await _set_cached_answer(cache_key, generated)

    citations_json: list[dict[str, Any]] = [
        c.model_dump(mode="json") for c in generated.citations
    ]
    debug_payload = dict(generated.retrieval_debug)
    debug_payload["cache_hit"] = cache_hit

    assistant_msg = ChatMessage(
        session_id=session.id,
        role="assistant",
        content=generated.answer,
        citations=citations_json,
        retrieval_debug=debug_payload,
    )
    db.add(assistant_msg)
    db.commit()
    db.refresh(assistant_msg)

    async def sse_generator() -> AsyncGenerator[str, None]:
        async for tok in stream_answer_tokens(generated.answer):
            yield f"event: token\ndata: {json.dumps({'token': tok})}\n\n"
        done_payload = {
            "message_id": str(assistant_msg.id),
            "answer": generated.answer,
            "citations": citations_json,
            "retrieval_debug": debug_payload,
        }
        yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"

    return StreamingResponse(sse_generator(), media_type="text/event-stream")


def _highlight_snippet(text: str, query: str) -> str:
    terms = [re.escape(t) for t in re.findall(r"[A-Za-z0-9]{3,}", query)]
    snippet = text
    if terms:
        pattern = re.compile(r"\b(" + "|".join(terms[:6]) + r")\b", flags=re.IGNORECASE)
        snippet = pattern.sub(r"**\1**", text)
    return snippet[:320]


@router.post("/api/search", response_model=SearchResponse)
async def search_transcripts_endpoint(
    q: str = Query(..., min_length=1, max_length=500),
    limit: int = Query(default=10, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SearchResponse:
    """Non-chat hybrid transcript search scoped to the current user's meetings."""
    retrieval = await retrieve_context(
        db=db,
        question=q,
        top_k_final=limit,
        expand_neighbors=False,
        owner_id=current_user.id,
    )
    hits = [
        SearchHit(
            meeting_id=rc.chunk.meeting_id,
            meeting_title=rc.meeting_title,
            chunk_id=rc.chunk.id,
            speaker_names=list(rc.chunk.speaker_names),
            start_ms=rc.chunk.start_ms,
            end_ms=rc.chunk.end_ms,
            snippet=_highlight_snippet(rc.chunk.text, q),
            score=rc.score,
        )
        for rc in retrieval.chunks[:limit]
    ]
    return SearchResponse(query=q, total=len(hits), hits=hits)
