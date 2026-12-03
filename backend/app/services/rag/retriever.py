from __future__ import annotations

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.clients.llm import LLMClientBase, get_llm_client
from app.core.config import get_settings
from app.models.enums import ChatScope, MeetingPlatform
from app.models.intelligence import ActionItem, Chunk, MeetingSummaryEmbedding, Summary
from app.models.meeting import Meeting, Participant, TranscriptSegment


class QueryUnderstanding(BaseModel):
    """Structured output of Stage 0 query understanding."""

    standalone_query: str
    speaker_name: str | None = None
    platform: MeetingPlatform | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    intent: str = "factual"  # factual | summary | action-items | speaker-specific | comparison


@dataclass(slots=True)
class RetrievedChunk:
    """Retrieved chunk with meeting metadata and score breakdown."""

    chunk: Chunk
    meeting_title: str
    score: float
    vector_rank: int | None = None
    fts_rank: int | None = None
    speaker_boost: float = 0.0
    is_neighbor: bool = False
    min_speaker_confidence: float = 1.0
    has_overlap: bool = False


@dataclass(slots=True)
class RetrievalResult:
    """Full output of the multi-stage retriever."""

    understanding: QueryUnderstanding
    shortlisted_meeting_ids: list[uuid.UUID]
    chunks: list[RetrievedChunk]
    action_items: list[ActionItem] = field(default_factory=list)
    summaries: list[Summary] = field(default_factory=list)
    retrieval_debug: dict[str, Any] = field(default_factory=dict)


def parse_date_filters(
    question: str,
    now: datetime | None = None,
) -> tuple[datetime | None, datetime | None]:
    """Extract relative date range filters ('today', 'yesterday', 'last week')."""
    ref = now or datetime.now(UTC)
    start_of_today = ref.replace(hour=0, minute=0, second=0, microsecond=0)
    lowered = question.lower()

    if "yesterday" in lowered:
        return start_of_today - timedelta(days=1), start_of_today
    if "today" in lowered:
        return start_of_today, start_of_today + timedelta(days=1)
    if "last week" in lowered or "past week" in lowered:
        return start_of_today - timedelta(days=7), start_of_today + timedelta(days=1)
    return None, None


def detect_intent(question: str) -> str:
    """Classify query intent deterministically."""
    lowered = question.lower()
    if any(kw in lowered for kw in ("action item", "todo", "to-do", "assigned", "task")):
        return "action-items"
    if any(kw in lowered for kw in ("summarize", "summary", "recap", "overview", "tldr")):
        return "summary"
    if any(
        kw in lowered
        for kw in ("compare", "across meetings", "difference between", "over time", "changed")
    ):
        return "comparison"
    if re.search(r"\bwhat did ([A-Z][a-z]+)\b", question):
        return "speaker-specific"
    return "factual"


def extract_speaker_hint(question: str, known_speakers: list[str] | None = None) -> str | None:
    """Extract speaker name from known participants or capitalized 'What did <Name>' pattern."""
    if known_speakers:
        lowered = question.lower()
        for name in known_speakers:
            first = name.strip().split()[0].lower()
            if name.lower() in lowered or (len(first) >= 3 and re.search(rf"\b{re.escape(first)}\b", lowered)):
                return name
    m = re.search(r"\b(?:what did|did|when did|how did)\s+([A-Z][a-z]{2,20})\b", question)
    if m:
        return m.group(1)
    return None


def extract_platform_hint(question: str) -> MeetingPlatform | None:
    """Detect optional platform filter from the question."""
    lowered = question.lower()
    if "google meet" in lowered or "gmeet" in lowered:
        return MeetingPlatform.MEET
    if "zoom" in lowered:
        return MeetingPlatform.ZOOM
    if "teams" in lowered:
        return MeetingPlatform.TEAMS
    return None


async def parse_query_understanding(
    question: str,
    history: list[dict[str, str]] | None = None,
    llm_client: LLMClientBase | None = None,
    known_speakers: list[str] | None = None,
    now: datetime | None = None,
) -> QueryUnderstanding:
    """Stage 0: rewrite query with chat history and extract filters + intent."""
    date_from, date_to = parse_date_filters(question, now=now)
    speaker_name = extract_speaker_hint(question, known_speakers=known_speakers)
    platform = extract_platform_hint(question)
    intent = detect_intent(question)

    standalone_query = question.strip()
    if history and not get_settings().MOCK_MODE and llm_client is not None:
        hist_text = "\n".join(f"{m['role']}: {m['content']}" for m in history[-4:])
        rewrite_prompt = (
            f"Conversation history:\n{hist_text}\n\n"
            f"Follow-up question: {question}\n"
            "Rewrite this as a self-contained search query in 1 sentence."
        )
        try:
            rewritten = await llm_client.generate_text(rewrite_prompt, temperature=0.0)
            if rewritten.strip():
                standalone_query = rewritten.strip()
        except Exception:
            pass

    return QueryUnderstanding(
        standalone_query=standalone_query,
        speaker_name=speaker_name,
        platform=platform,
        date_from=date_from,
        date_to=date_to,
        intent=intent,
    )


def reciprocal_rank_fusion(
    ranked_lists: list[list[uuid.UUID]],
    k: int = 60,
) -> dict[uuid.UUID, float]:
    """Merge multiple ranked ID lists using Reciprocal Rank Fusion."""
    scores: dict[uuid.UUID, float] = defaultdict(float)
    for rlist in ranked_lists:
        for rank, item_id in enumerate(rlist, start=1):
            scores[item_id] += 1.0 / (k + rank)
    return dict(scores)


async def retrieve_context(
    db: Session,
    question: str,
    scope: ChatScope = ChatScope.ALL,
    meeting_ids: list[uuid.UUID] | None = None,
    history: list[dict[str, str]] | None = None,
    llm_client: LLMClientBase | None = None,
    top_k_final: int = 8,
    expand_neighbors: bool = True,
    enable_rerank: bool = False,
    owner_id: uuid.UUID | None = None,
) -> RetrievalResult:
    """Execute the multi-stage hybrid RAG retrieval pipeline."""
    client = llm_client or get_llm_client()

    speaker_stmt = select(Participant.display_name).distinct()
    if owner_id is not None:
        speaker_stmt = speaker_stmt.join(Meeting, Meeting.id == Participant.meeting_id).where(
            Meeting.owner_id == owner_id
        )
    known_speakers = list(db.scalars(speaker_stmt).all())
    understanding = await parse_query_understanding(
        question=question,
        history=history,
        llm_client=client,
        known_speakers=known_speakers,
    )

    query_embedding = (await client.embed_texts([understanding.standalone_query]))[0]

    # Stage 1: Coarse meeting shortlist (strictly isolated by owner_id when provided)
    if scope in {ChatScope.MEETING, ChatScope.SELECTED} and meeting_ids:
        if owner_id is not None:
            shortlisted_ids = list(
                db.scalars(
                    select(Meeting.id).where(
                        Meeting.id.in_(meeting_ids),
                        Meeting.owner_id == owner_id,
                    )
                ).all()
            )
        else:
            shortlisted_ids = list(meeting_ids)
    else:
        stmt = (
            select(Meeting.id)
            .outerjoin(
                MeetingSummaryEmbedding,
                MeetingSummaryEmbedding.meeting_id == Meeting.id,
            )
        )
        if owner_id is not None:
            stmt = stmt.where(Meeting.owner_id == owner_id)
        if understanding.platform is not None:
            stmt = stmt.where(Meeting.platform == understanding.platform)
        if understanding.date_from is not None:
            stmt = stmt.where(Meeting.created_at >= understanding.date_from)
        if understanding.date_to is not None:
            stmt = stmt.where(Meeting.created_at <= understanding.date_to)

        stmt = stmt.order_by(
            MeetingSummaryEmbedding.embedding.cosine_distance(query_embedding).asc().nullslast()
        ).limit(10)
        shortlisted_ids = list(db.scalars(stmt).all())

    if not shortlisted_ids:
        return RetrievalResult(
            understanding=understanding,
            shortlisted_meeting_ids=[],
            chunks=[],
            retrieval_debug={"stage1_meetings": 0},
        )

    # Stage 2: Fine hybrid search (pgvector cosine + tsvector FTS + trigram speaker match)
    vec_stmt = (
        select(Chunk.id)
        .where(Chunk.meeting_id.in_(shortlisted_ids), Chunk.embedding.is_not(None))
        .order_by(Chunk.embedding.cosine_distance(query_embedding).asc())
        .limit(20)
    )
    vec_ids = list(db.scalars(vec_stmt).all())

    ts_query = func.websearch_to_tsquery("english", understanding.standalone_query)
    fts_stmt = (
        select(Chunk.id)
        .where(Chunk.meeting_id.in_(shortlisted_ids), Chunk.tsv.op("@@")(ts_query))
        .order_by(func.ts_rank_cd(Chunk.tsv, ts_query).desc())
        .limit(20)
    )
    fts_ids = list(db.scalars(fts_stmt).all())

    # Fallback OR-ed keywords when strict websearch_to_tsquery yields 0 hits
    if not fts_ids:
        tokens = [t for t in re.findall(r"[A-Za-z0-9]{3,}", understanding.standalone_query)]
        if tokens:
            or_query = func.to_tsquery("english", " | ".join(tokens[:8]))
            fts_ids = list(
                db.scalars(
                    select(Chunk.id)
                    .where(Chunk.meeting_id.in_(shortlisted_ids), Chunk.tsv.op("@@")(or_query))
                    .order_by(func.ts_rank_cd(Chunk.tsv, or_query).desc())
                    .limit(20)
                ).all()
            )

    rrf_scores = reciprocal_rank_fusion([vec_ids, fts_ids], k=60)
    vec_rank_map = {cid: idx for idx, cid in enumerate(vec_ids, start=1)}
    fts_rank_map = {cid: idx for idx, cid in enumerate(fts_ids, start=1)}

    candidate_ids = list(rrf_scores.keys())
    if not candidate_ids:
        return RetrievalResult(
            understanding=understanding,
            shortlisted_meeting_ids=shortlisted_ids,
            chunks=[],
            retrieval_debug={"stage1_meetings": len(shortlisted_ids), "stage2_candidates": 0},
        )

    chunks_by_id = {
        c.id: c for c in db.scalars(select(Chunk).where(Chunk.id.in_(candidate_ids))).all()
    }
    meetings_by_id = {
        m.id: m for m in db.scalars(select(Meeting).where(Meeting.id.in_(shortlisted_ids))).all()
    }

    # Trigram speaker match & speaker-aware boost
    trigram_matched_names: set[str] = set()
    if understanding.speaker_name:
        trigram_matched_names = set(
            db.scalars(
                select(Participant.display_name).where(
                    Participant.meeting_id.in_(shortlisted_ids),
                    Participant.display_name.ilike(f"%{understanding.speaker_name}%"),
                )
            ).all()
        )
        trigram_matched_names.add(understanding.speaker_name)

    scored: list[RetrievedChunk] = []
    query_terms = set(re.findall(r"[a-z0-9]{3,}", understanding.standalone_query.lower()))

    for cid, base_rrf in rrf_scores.items():
        ch = chunks_by_id.get(cid)
        if ch is None:
            continue

        speaker_boost = 0.0
        if understanding.speaker_name:
            target_lower = understanding.speaker_name.lower()
            if any(
                target_lower in s.lower() or s in trigram_matched_names for s in ch.speaker_names
            ):
                speaker_boost = 0.02

        lexical_bonus = 0.0
        if enable_rerank and query_terms:
            chunk_terms = set(re.findall(r"[a-z0-9]{3,}", ch.text.lower()))
            overlap = len(query_terms & chunk_terms) / max(1, len(query_terms))
            lexical_bonus = overlap * 0.015

        # Inspect underlying segment confidence/overlap metadata
        segs = (
            list(
                db.scalars(
                    select(TranscriptSegment).where(TranscriptSegment.id.in_(ch.segment_ids))
                ).all()
            )
            if ch.segment_ids
            else []
        )
        min_conf = min((s.speaker_confidence for s in segs), default=1.0)
        has_ov = any(s.is_overlap for s in segs)

        m_obj = meetings_by_id.get(ch.meeting_id)
        scored.append(
            RetrievedChunk(
                chunk=ch,
                meeting_title=m_obj.title if m_obj else "Meeting",
                score=round(base_rrf + speaker_boost + lexical_bonus, 6),
                vector_rank=vec_rank_map.get(cid),
                fts_rank=fts_rank_map.get(cid),
                speaker_boost=speaker_boost,
                min_speaker_confidence=min_conf,
                has_overlap=has_ov,
            )
        )

    scored.sort(key=lambda item: -item.score)
    winners = scored[:top_k_final]

    # Stage 5: Expand context with adjacent neighboring chunk in same meeting
    if expand_neighbors and winners:
        seen_ids = {w.chunk.id for w in winners}
        neighbors_to_add: list[RetrievedChunk] = []
        for w in winners[:3]:
            nxt = db.scalar(
                select(Chunk)
                .where(
                    Chunk.meeting_id == w.chunk.meeting_id,
                    Chunk.start_ms > w.chunk.start_ms,
                )
                .order_by(Chunk.start_ms.asc())
                .limit(1)
            )
            if nxt is not None and nxt.id not in seen_ids:
                seen_ids.add(nxt.id)
                neighbors_to_add.append(
                    RetrievedChunk(
                        chunk=nxt,
                        meeting_title=w.meeting_title,
                        score=round(w.score * 0.85, 6),
                        is_neighbor=True,
                    )
                )
        winners.extend(neighbors_to_add)

    # Pull ActionItems & Summaries when relevant
    action_items: list[ActionItem] = []
    summaries: list[Summary] = []
    if understanding.intent in {"action-items", "summary", "speaker-specific", "factual"}:
        ai_stmt = select(ActionItem).where(ActionItem.meeting_id.in_(shortlisted_ids))
        if understanding.speaker_name:
            ai_stmt = ai_stmt.where(
                ActionItem.owner_name.ilike(f"%{understanding.speaker_name}%")
            )
        action_items = list(db.scalars(ai_stmt.limit(10)).all())
        summaries = list(
            db.scalars(select(Summary).where(Summary.meeting_id.in_(shortlisted_ids))).all()
        )

    debug = {
        "intent": understanding.intent,
        "speaker_filter": understanding.speaker_name,
        "platform_filter": understanding.platform.value if understanding.platform else None,
        "stage1_meetings": len(shortlisted_ids),
        "vector_hits": len(vec_ids),
        "fts_hits": len(fts_ids),
        "returned_chunks": len(winners),
        "top_scores": [
            {
                "chunk_id": str(w.chunk.id),
                "score": w.score,
                "vector_rank": w.vector_rank,
                "fts_rank": w.fts_rank,
                "speaker_boost": w.speaker_boost,
                "is_neighbor": w.is_neighbor,
            }
            for w in winners
        ],
    }

    return RetrievalResult(
        understanding=understanding,
        shortlisted_meeting_ids=shortlisted_ids,
        chunks=winners,
        action_items=action_items,
        summaries=summaries,
        retrieval_debug=debug,
    )
