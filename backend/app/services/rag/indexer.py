from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.clients.llm import LLMClientBase, get_llm_client
from app.core.logging import get_logger
from app.models.enums import SpeakerSource
from app.models.intelligence import Chunk, MeetingSummaryEmbedding, Summary
from app.models.meeting import Meeting, TranscriptSegment
from app.services.transcript.turns import MergedTurn, TurnInput, merge_segments_into_turns

logger = get_logger(__name__)


def estimate_tokens(text: str) -> int:
    """Estimate token count deterministically (~1.3 tokens per whitespace word)."""
    words = len(text.split())
    return max(1, int(round(words * 1.3))) if words else 0


@dataclass(slots=True)
class DraftChunk:
    """In-memory speaker-turn chunk before embedding."""

    segment_ids: list[uuid.UUID]
    speaker_names: list[str]
    start_ms: int
    end_ms: int
    raw_lines: list[str]
    token_count: int


def _format_turn_line(turn: MergedTurn) -> str:
    sec = turn.start_ms // 1000
    mm, ss = divmod(sec, 60)
    return f"[{mm:02d}:{ss:02d}] {turn.speaker_name}: {turn.text}"


def build_speaker_turn_chunks(
    meeting: Meeting,
    turns: list[MergedTurn],
    target_min_tokens: int = 200,
    target_max_tokens: int = 400,
) -> list[tuple[DraftChunk, str]]:
    """Group consecutive speaker turns into 200-400 token chunks with 1-turn overlap.

    - Never splits mid-turn unless a single turn exceeds target_max_tokens.
    - Keeps turns sharing an overlap_group_id together when possible.
    - Returns (DraftChunk, contextualized_embedding_text) pairs.
    """
    if not turns:
        return []

    date_str = (meeting.started_at or meeting.created_at).strftime("%Y-%m-%d")
    results: list[tuple[DraftChunk, str]] = []

    i = 0
    n = len(turns)
    while i < n:
        group_turns: list[MergedTurn] = []
        running_tokens = 0
        j = i

        while j < n:
            t = turns[j]
            line = _format_turn_line(t)
            t_tokens = estimate_tokens(line)

            # Always include at least one turn; stop if adding exceeds target_max_tokens
            # unless the next turn belongs to the same active overlap_group_id.
            same_overlap_group = (
                bool(group_turns)
                and t.overlap_group_id is not None
                and group_turns[-1].overlap_group_id == t.overlap_group_id
            )
            if (
                group_turns
                and running_tokens >= target_min_tokens
                and running_tokens + t_tokens > target_max_tokens
                and not same_overlap_group
            ):
                break

            group_turns.append(t)
            running_tokens += t_tokens
            j += 1

            if running_tokens >= target_max_tokens and not same_overlap_group:
                break

        seg_ids: list[uuid.UUID] = []
        speakers: list[str] = []
        raw_lines: list[str] = []
        for gt in group_turns:
            seg_ids.extend(gt.segment_ids)
            if gt.speaker_name not in speakers:
                speakers.append(gt.speaker_name)
            raw_lines.append(_format_turn_line(gt))

        body_text = "\n".join(raw_lines)
        contextualized = (
            f"Meeting: {meeting.title} | Date: {date_str} | Speakers: {', '.join(speakers)}\n"
            f"{body_text}"
        )

        draft = DraftChunk(
            segment_ids=seg_ids,
            speaker_names=speakers,
            start_ms=group_turns[0].start_ms,
            end_ms=group_turns[-1].end_ms,
            raw_lines=raw_lines,
            token_count=estimate_tokens(contextualized),
        )
        results.append((draft, contextualized))

        if j >= n:
            break
        # 1-turn overlap when more than 1 turn was consumed
        i = j - 1 if (j - i) > 1 else j

    return results


async def _embed_in_batches(
    llm: LLMClientBase,
    texts: list[str],
    batch_size: int = 16,
    max_retries: int = 2,
) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start : start + batch_size]
        last_exc: Exception | None = None
        for _ in range(max_retries + 1):
            try:
                vectors.extend(await llm.embed_texts(batch))
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc
        if last_exc is not None:
            raise last_exc
    return vectors


async def index_meeting(
    db: Session,
    meeting: Meeting,
    llm_client: LLMClientBase | None = None,
    target_min_tokens: int = 200,
    target_max_tokens: int = 400,
) -> int:
    """Idempotently chunk, contextualize, and embed a meeting + its summary into pgvector."""
    client = llm_client or get_llm_client()

    segments = list(
        db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.meeting_id == meeting.id)
            .order_by(TranscriptSegment.start_ms.asc())
        ).all()
    )
    turns = merge_segments_into_turns(
        [
            TurnInput(
                id=s.id,
                participant_id=s.participant_id,
                speaker_name=s.speaker_name,
                speaker_source=s.speaker_source or SpeakerSource.UNKNOWN,
                speaker_confidence=s.speaker_confidence,
                start_ms=s.start_ms,
                end_ms=s.end_ms,
                text=s.text,
                is_overlap=s.is_overlap,
                overlap_group_id=s.overlap_group_id,
            )
            for s in segments
        ]
    )

    chunk_pairs = build_speaker_turn_chunks(
        meeting,
        turns,
        target_min_tokens=target_min_tokens,
        target_max_tokens=target_max_tokens,
    )

    from app.services.pii import redact_pii_text, should_redact_pii

    redact_enabled, _ = should_redact_pii(db, meeting)
    if redact_enabled:
        for draft_chunk, _ in chunk_pairs:
            draft_chunk.raw_lines = [redact_pii_text(ln) for ln in draft_chunk.raw_lines]

    texts_to_embed = [redact_pii_text(ctx) if redact_enabled else ctx for _, ctx in chunk_pairs]
    summary = db.scalar(select(Summary).where(Summary.meeting_id == meeting.id))
    summary_tldr = (
        redact_pii_text(summary.tldr)
        if (summary and redact_enabled)
        else (summary.tldr if summary else "")
    )
    summary_text = (
        f"Meeting: {meeting.title}\nSummary: {summary_tldr}"
        if summary is not None
        else f"Meeting: {meeting.title}"
    )

    all_embeddings = await _embed_in_batches(client, texts_to_embed + [summary_text])
    chunk_embeddings = all_embeddings[: len(texts_to_embed)]
    summary_embedding = all_embeddings[-1]

    # Idempotent replace inside transaction
    db.execute(delete(Chunk).where(Chunk.meeting_id == meeting.id))
    db.execute(
        delete(MeetingSummaryEmbedding).where(MeetingSummaryEmbedding.meeting_id == meeting.id)
    )

    for (draft, ctx_text), emb in zip(chunk_pairs, chunk_embeddings, strict=True):
        db.add(
            Chunk(
                meeting_id=meeting.id,
                segment_ids=draft.segment_ids,
                speaker_names=draft.speaker_names,
                start_ms=draft.start_ms,
                end_ms=draft.end_ms,
                text=ctx_text,
                embedding=emb,
                token_count=draft.token_count,
            )
        )

    db.add(MeetingSummaryEmbedding(meeting_id=meeting.id, embedding=summary_embedding))
    db.commit()

    logger.info("Indexed meeting_id=%s chunks=%d", meeting.id, len(chunk_pairs))
    return len(chunk_pairs)
