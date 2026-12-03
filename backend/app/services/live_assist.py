from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any

import redis.asyncio as aioredis
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.clients.llm import LLMClientBase, get_llm_client
from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.enums import ChatScope
from app.models.intelligence import Chunk
from app.models.meeting import Meeting, Participant, TranscriptSegment
from app.models.user import User
from app.schemas.live_assist import (
    LiveAskResponse,
    LiveCatchupOutput,
    LiveCatchupResponse,
)
from app.services.rag.generator import generate_rag_answer
from app.services.rag.indexer import index_meeting
from app.services.rag.retriever import retrieve_context

logger = get_logger(__name__)

_MEMORY_CATCHUP_CACHE: dict[str, str] = {}
_MEMORY_INDEX_TS: dict[uuid.UUID, float] = {}

_CATCHUP_SYSTEM_PROMPT = """You are a live meeting catch-up assistant.
Schema name: LiveCatchupOutput.
Given transcript segments (and optionally a previous catch-up summary to update incrementally),
return valid JSON matching LiveCatchupOutput:
{
  "bullets": ["3 to 5 concise bullets summarizing what happened"],
  "decisions_so_far": ["decisions made so far"],
  "current_topic": "short phrase for the current topic",
  "open_questions": ["unresolved questions raised so far"],
  "mentions_of_user": ["what was said about or assigned to the requesting user, if any"]
}
Rules:
- Segments marked [IN PROGRESS] are partial real-time transcripts; label any point relying solely on them as "(in progress)".
- Never invent facts not present in the transcript."""


class _CachedCatchupEntry(BaseModel):
    response: LiveCatchupResponse
    last_covered_ms: int
    segment_count: int


def clear_live_assist_caches() -> None:
    """Clear in-memory catchup and lazy-index caches (for tests)."""
    _MEMORY_CATCHUP_CACHE.clear()
    _MEMORY_INDEX_TS.clear()


async def _get_cached_catchup(cache_key: str) -> _CachedCatchupEntry | None:
    try:
        client = aioredis.Redis.from_url(
            get_settings().REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
        )
        try:
            raw = await client.get(cache_key)
            if raw:
                return _CachedCatchupEntry.model_validate_json(raw)
        finally:
            await client.aclose()
    except Exception:
        pass
    raw_mem = _MEMORY_CATCHUP_CACHE.get(cache_key)
    if raw_mem:
        return _CachedCatchupEntry.model_validate_json(raw_mem)
    return None


async def _set_cached_catchup(
    cache_key: str,
    entry: _CachedCatchupEntry,
    ttl_sec: int = 3600,
) -> None:
    serialized = entry.model_dump_json()
    _MEMORY_CATCHUP_CACHE[cache_key] = serialized
    try:
        client = aioredis.Redis.from_url(
            get_settings().REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
        )
        try:
            await client.set(cache_key, serialized, ex=ttl_sec)
        finally:
            await client.aclose()
    except Exception:
        pass


def _format_segments_for_catchup(
    segments: list[TranscriptSegment],
    only_final_plus_latest_partial: bool = True,
) -> tuple[str, bool]:
    finalized = [s for s in segments if s.is_final]
    partials = [s for s in segments if not s.is_final]
    chosen: list[TranscriptSegment] = list(finalized)
    has_partial = False
    if only_final_plus_latest_partial and partials:
        chosen.append(partials[-1])
        has_partial = True
    elif partials:
        chosen.extend(partials)
        has_partial = True

    chosen.sort(key=lambda s: (s.start_ms, s.end_ms))
    lines = []
    for s in chosen:
        tag = " [IN PROGRESS]" if not s.is_final else ""
        lines.append(f"[{s.start_ms}ms - {s.end_ms}ms]{tag} {s.speaker_name}: {s.text}")
    return "\n".join(lines), has_partial


async def generate_live_catchup(
    db: Session,
    meeting: Meeting,
    requesting_user: User,
    minutes: int | None = None,
    llm_client: LLMClientBase | None = None,
) -> LiveCatchupResponse:
    """Build or incrementally update a live catch-up summary with 30s cache invalidation."""
    client = llm_client or get_llm_client()
    stmt = (
        select(TranscriptSegment)
        .where(TranscriptSegment.meeting_id == meeting.id)
        .order_by(TranscriptSegment.start_ms.asc(), TranscriptSegment.end_ms.asc())
    )
    if minutes is not None and minutes > 0:
        stmt = stmt.where(TranscriptSegment.start_ms <= minutes * 60_000)

    segments = list(db.scalars(stmt).all())
    if not segments:
        return LiveCatchupResponse(
            meeting_id=meeting.id,
            bullets=["Meeting has just started; no transcript segments captured yet."],
            decisions_so_far=[],
            current_topic="Waiting for discussion",
            open_questions=[],
            mentions_of_user=[],
            has_partial_segments=False,
            last_covered_ms=0,
            generated_at=datetime.now(UTC),
            cache_hit=False,
        )

    latest_ms = max(s.end_ms for s in segments)
    cache_key = f"vinxa:catchup:{meeting.id}:{minutes or 'all'}:{requesting_user.id}"
    cached = await _get_cached_catchup(cache_key)

    # Return cached catch-up if <= 30 seconds of new transcript has arrived
    if cached is not None and (latest_ms - cached.last_covered_ms) <= 30_000:
        resp = cached.response.model_copy(update={"cache_hit": True})
        return resp

    participants = list(
        db.scalars(select(Participant).where(Participant.meeting_id == meeting.id)).all()
    )
    user_is_participant = any(
        p.display_name.strip().lower() == requesting_user.name.strip().lower()
        for p in participants
    )

    if cached is not None and cached.last_covered_ms > 0:
        # Incremental mode: previous summary + only new segments
        new_segs = [s for s in segments if s.end_ms > cached.last_covered_ms]
        transcript_block, has_partial = _format_segments_for_catchup(new_segs)
        prev_block = (
            "Previous summary:\n"
            + "\n".join(f"- {b}" for b in cached.response.bullets)
            + f"\nPrevious topic: {cached.response.current_topic}\n"
            + f"Previous decisions: {cached.response.decisions_so_far}\n\n"
        )
    else:
        transcript_block, has_partial = _format_segments_for_catchup(segments)
        prev_block = ""

    user_hint = (
        f"Requesting user (participant): {requesting_user.name}"
        if user_is_participant
        else f"Requesting user: {requesting_user.name}"
    )
    prompt = (
        f"Meeting: {meeting.title}\n"
        f"{user_hint}\n\n"
        f"{prev_block}"
        f"Transcript segments:\n{transcript_block}"
    )

    import asyncio

    try:
        out = await asyncio.wait_for(
            client.generate_json(
                prompt=prompt,
                schema=LiveCatchupOutput,
                system_prompt=_CATCHUP_SYSTEM_PROMPT,
            ),
            timeout=12.0,
        )
    except Exception as exc:
        logger.warning("Live catchup LLM fallback used for meeting_id=%s: %s", meeting.id, exc)
        from app.clients.llm import MockLLMClient

        out = await MockLLMClient().generate_json(
            prompt=prompt,
            schema=LiveCatchupOutput,
            system_prompt=_CATCHUP_SYSTEM_PROMPT,
        )

    response = LiveCatchupResponse(
        meeting_id=meeting.id,
        bullets=out.bullets[:5] or ["Meeting discussion is underway."],
        decisions_so_far=out.decisions_so_far,
        current_topic=out.current_topic,
        open_questions=out.open_questions,
        mentions_of_user=out.mentions_of_user if user_is_participant else [],
        has_partial_segments=has_partial,
        last_covered_ms=latest_ms,
        generated_at=datetime.now(UTC),
        cache_hit=False,
    )
    await _set_cached_catchup(
        cache_key,
        _CachedCatchupEntry(
            response=response,
            last_covered_ms=latest_ms,
            segment_count=len(segments),
        ),
    )
    return response


async def _ensure_lazy_live_chunks(
    db: Session,
    meeting: Meeting,
    llm_client: LLMClientBase,
) -> None:
    """Lazily re-index live meeting chunks at most once every 60s (or when unindexed)."""
    now = time.monotonic()
    last_ts = _MEMORY_INDEX_TS.get(meeting.id, 0.0)
    chunk_count = int(
        db.scalar(select(func.count(Chunk.id)).where(Chunk.meeting_id == meeting.id)) or 0
    )
    if chunk_count > 0 and (now - last_ts) < 60.0:
        return

    final_count = int(
        db.scalar(
            select(func.count(TranscriptSegment.id)).where(
                TranscriptSegment.meeting_id == meeting.id,
                TranscriptSegment.is_final.is_(True),
            )
        )
        or 0
    )
    if final_count > 0:
        await index_meeting(db, meeting, llm_client=llm_client)
        _MEMORY_INDEX_TS[meeting.id] = now


async def answer_live_question(
    db: Session,
    meeting: Meeting,
    question: str,
    llm_client: LLMClientBase | None = None,
) -> LiveAskResponse:
    """Answer a mid-meeting question restricted to this meeting's current transcript."""
    t0 = time.monotonic()
    client = llm_client or get_llm_client()
    await _ensure_lazy_live_chunks(db, meeting, client)

    retrieval = await retrieve_context(
        db=db,
        question=question,
        scope=ChatScope.MEETING,
        meeting_ids=[meeting.id],
        llm_client=client,
        top_k_final=6,
        expand_neighbors=False,
        owner_id=meeting.owner_id,
    )
    import asyncio

    try:
        generated = await asyncio.wait_for(
            generate_rag_answer(
                question=question,
                retrieval=retrieval,
                llm_client=client,
            ),
            timeout=12.0,
        )
    except Exception as exc:
        logger.warning("Live ask LLM fallback used for meeting_id=%s: %s", meeting.id, exc)
        from app.clients.llm import MockLLMClient

        generated = await generate_rag_answer(
            question=question,
            retrieval=retrieval,
            llm_client=MockLLMClient(),
        )

    # Check if any cited segment is still partial (is_final=False)
    cited_seg_ids = [sid for c in generated.citations for sid in c.segment_ids]
    partial_ids: set[uuid.UUID] = set()
    if cited_seg_ids:
        partial_ids = set(
            db.scalars(
                select(TranscriptSegment.id).where(
                    TranscriptSegment.id.in_(cited_seg_ids),
                    TranscriptSegment.is_final.is_(False),
                )
            ).all()
        )

    has_partial = False
    for cit in generated.citations:
        if any(sid in partial_ids for sid in cit.segment_ids):
            has_partial = True
            if "(in progress)" not in cit.quote:
                cit.quote = f"{cit.quote} (in progress)"

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    return LiveAskResponse(
        meeting_id=meeting.id,
        answer=generated.answer,
        citations=generated.citations,
        has_partial_citations=has_partial,
        latency_ms=elapsed_ms,
        generated_at=datetime.now(UTC),
    )
