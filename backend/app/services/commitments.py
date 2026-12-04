from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clients.llm import LLMClientBase, get_llm_client
from app.core.logging import get_logger
from app.models.enums import ChatScope, CommitmentStatus
from app.models.intelligence import ActionItem, Commitment
from app.models.meeting import Meeting, Participant, TranscriptSegment
from app.schemas.commitments import (
    CommitmentExtractionOutput,
    CommitmentJudgeOutput,
    CommitmentRead,
    MeetingBriefCommitment,
    MeetingBriefResponse,
)
from app.services.insights import (
    format_transcript_for_llm,
    match_owner_participant,
)
from app.services.rag.generator import CitationItem, GeneratedAnswer, format_citation_label
from app.services.rag.retriever import retrieve_context

logger = get_logger(__name__)

_WEEKDAY_MAP = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}

_EXTRACTION_SYSTEM_PROMPT = """You are a precise Commitment Extraction engine.
Schema name: CommitmentExtractionOutput.
Extract ONLY concrete promises or assignments where a specific named person commits or is assigned to do something
(e.g., "I'll send the report by Friday", "Priya will check with legal").
Return valid JSON matching CommitmentExtractionOutput:
{
  "commitments": [
    {
      "owner_name": "Full Speaker/Owner Name",
      "text": "Concise normalized commitment",
      "quote": "Exact verbatim quote from transcript",
      "promised_at_ms": 12000,
      "due_phrase": "by Friday" or null,
      "due_date": "YYYY-MM-DD" or null,
      "confidence": 0.9
    }
  ]
}
Rules:
- Never invent owners or dates. If no specific owner or no clear task exists, omit it or give confidence < 0.5.
- Include the exact verbatim quote and millisecond timestamp from the transcript."""

_JUDGE_SYSTEM_PROMPT = """You are a Commitment Follow-up Judge.
Schema name: CommitmentJudgeOutput.
Given an earlier commitment and transcript excerpts from a later meeting by the same person, decide if the commitment was:
- "done": clearly reported as completed/sent/finished/resolved
- "in_progress": actively being worked on or partially done
- "not_mentioned": not addressed or ignored
Return valid JSON matching CommitmentJudgeOutput:
{"outcome": "done|in_progress|not_mentioned", "evidence_quote": "...", "timestamp_ms": 12000}"""


def resolve_relative_due_date(phrase: str | None, reference_date: date) -> date | None:
    """Resolve relative date phrases ('by Friday', 'next week', 'tomorrow') from meeting date."""
    if not phrase:
        return None
    cleaned = phrase.strip().lower()
    if not cleaned:
        return None

    iso_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", cleaned)
    if iso_match:
        try:
            return date.fromisoformat(iso_match.group(1))
        except ValueError:
            pass

    if "yesterday" in cleaned:
        return reference_date - timedelta(days=1)
    if "today" in cleaned or "end of day" in cleaned or "eod" in cleaned:
        return reference_date
    if "tomorrow" in cleaned:
        return reference_date + timedelta(days=1)
    if "next week" in cleaned:
        days_ahead = (4 - reference_date.weekday()) % 7 + 7  # Friday of next week
        return reference_date + timedelta(days=days_ahead)

    in_days = re.search(r"\bin\s+(\d+)\s+days?\b", cleaned)
    if in_days:
        return reference_date + timedelta(days=int(in_days.group(1)))

    for name, target_wd in _WEEKDAY_MAP.items():
        if name in cleaned:
            delta = (target_wd - reference_date.weekday()) % 7
            if delta == 0 and "next" in cleaned:
                delta = 7
            elif "next " + name in cleaned and delta < 7:
                delta += 7
            return reference_date + timedelta(days=delta)

    return None


def _nearest_segment_id(
    segments: list[TranscriptSegment],
    timestamp_ms: int,
) -> uuid.UUID | None:
    if not segments:
        return None
    return min(segments, key=lambda s: abs(s.start_ms - timestamp_ms)).id


def _is_vague_owner(owner_name: str) -> bool:
    lowered = owner_name.strip().lower()
    return not lowered or lowered in {
        "someone",
        "somebody",
        "everyone",
        "anyone",
        "team",
        "we",
        "unknown",
        "unknown speaker",
        "system",
    }


def _find_matching_action_item(
    action_items: list[ActionItem],
    owner_name: str,
    text: str,
) -> ActionItem | None:
    owner_lower = owner_name.strip().lower()
    first = owner_lower.split()[0] if owner_lower else ""
    text_tokens = set(re.findall(r"[a-z0-9]{3,}", text.lower()))
    for ai in action_items:
        ai_owner = ai.owner_name.strip().lower()
        if ai_owner != owner_lower and (not first or first not in ai_owner):
            continue
        ai_tokens = set(re.findall(r"[a-z0-9]{3,}", ai.description.lower()))
        if text_tokens and ai_tokens and len(text_tokens & ai_tokens) >= min(2, len(text_tokens)):
            return ai
    return None


async def extract_commitments_for_meeting(
    db: Session,
    meeting: Meeting,
    llm_client: LLMClientBase | None = None,
    confidence_threshold: float = 0.6,
) -> list[Commitment]:
    """Extract commitments from a meeting transcript idempotently and link to action items."""
    client = llm_client or get_llm_client()
    segments = list(
        db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.meeting_id == meeting.id)
            .order_by(TranscriptSegment.start_ms.asc())
        ).all()
    )
    if not segments:
        return []

    participants = list(
        db.scalars(select(Participant).where(Participant.meeting_id == meeting.id)).all()
    )
    action_items = list(
        db.scalars(select(ActionItem).where(ActionItem.meeting_id == meeting.id)).all()
    )
    meeting_date = (meeting.started_at or meeting.created_at).date()

    transcript_text = format_transcript_for_llm(segments)
    prompt = (
        f"Meeting title: {meeting.title}\n"
        f"Meeting date: {meeting_date.isoformat()}\n\n"
        f"Transcript:\n{transcript_text}"
    )

    try:
        extraction = await client.generate_json(
            prompt=prompt,
            schema=CommitmentExtractionOutput,
            system_prompt=_EXTRACTION_SYSTEM_PROMPT,
        )
    except Exception as exc:
        from app.clients.llm import MockLLMClient

        logger.warning("Commitment extraction LLM fallback for meeting_id=%s (%s)", meeting.id, exc)
        extraction = await MockLLMClient().generate_json(
            prompt=prompt,
            schema=CommitmentExtractionOutput,
            system_prompt=_EXTRACTION_SYSTEM_PROMPT,
        )

    existing = list(db.scalars(select(Commitment).where(Commitment.meeting_id == meeting.id)).all())
    existing_keys = {
        (c.owner_name.strip().lower(), c.source_segment_id, c.text.strip().lower())
        for c in existing
    }

    created_or_kept: list[Commitment] = list(existing)
    for item in extraction.commitments:
        if item.confidence < confidence_threshold:
            continue
        if _is_vague_owner(item.owner_name) or len(item.text.strip()) < 5:
            continue

        resolved_due = item.due_date or resolve_relative_due_date(item.due_phrase, meeting_date)
        seg_id = _nearest_segment_id(segments, item.promised_at_ms)
        owner_p = match_owner_participant(item.owner_name, participants)
        canonical_owner = owner_p.display_name if owner_p else item.owner_name.strip()

        dedupe_key = (canonical_owner.strip().lower(), seg_id, item.text.strip().lower())
        if dedupe_key in existing_keys:
            continue

        # Also avoid duplicating same segment + owner even if wording varies slightly
        if any(
            c.owner_name.strip().lower() == canonical_owner.strip().lower()
            and c.source_segment_id == seg_id
            for c in created_or_kept
        ):
            continue

        linked_ai = _find_matching_action_item(action_items, canonical_owner, item.text)
        row = Commitment(
            meeting_id=meeting.id,
            speaker_participant_id=owner_p.id if owner_p else None,
            owner_name=canonical_owner,
            text=item.text.strip(),
            quote=item.quote.strip() or item.text.strip(),
            source_segment_id=seg_id,
            promised_at_ms=max(0, item.promised_at_ms),
            due_date=resolved_due,
            status=CommitmentStatus.OPEN,
            action_item_id=linked_ai.id if linked_ai else None,
            confidence=round(float(item.confidence), 3),
        )
        db.add(row)
        existing_keys.add(dedupe_key)
        created_or_kept.append(row)

    db.commit()
    for c in created_or_kept:
        db.refresh(c)

    logger.info(
        "Extracted commitments for meeting_id=%s count=%d", meeting.id, len(created_or_kept)
    )
    return created_or_kept


async def evaluate_commitments_followup(
    db: Session,
    meeting: Meeting,
    llm_client: LLMClientBase | None = None,
) -> list[Commitment]:
    """Check open/overdue prior commitments for participants in this meeting and update status."""
    client = llm_client or get_llm_client()
    participants = list(
        db.scalars(select(Participant).where(Participant.meeting_id == meeting.id)).all()
    )
    participant_names = [p.display_name.strip() for p in participants if p.display_name.strip()]
    if not participant_names:
        return []

    prior_open = list(
        db.scalars(
            select(Commitment)
            .join(Meeting, Meeting.id == Commitment.meeting_id)
            .where(
                Meeting.owner_id == meeting.owner_id,
                Commitment.meeting_id != meeting.id,
                Commitment.status.in_([CommitmentStatus.OPEN, CommitmentStatus.OVERDUE]),
            )
            .order_by(Commitment.created_at.asc())
        ).all()
    )
    if not prior_open:
        return []

    segments = list(
        db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.meeting_id == meeting.id)
            .order_by(TranscriptSegment.start_ms.asc())
        ).all()
    )
    if not segments:
        return []

    updated: list[Commitment] = []
    for comm in prior_open:
        owner_lower = comm.owner_name.strip().lower()
        owner_first = owner_lower.split()[0] if owner_lower else ""
        if not any(
            owner_lower == pn.lower() or (len(owner_first) >= 3 and owner_first in pn.lower())
            for pn in participant_names
        ):
            continue

        # Hybrid retrieval scoped to the new meeting + speaker + topic keywords
        retrieval = await retrieve_context(
            db=db,
            question=f"What did {comm.owner_name} say about: {comm.text}?",
            scope=ChatScope.MEETING,
            meeting_ids=[meeting.id],
            llm_client=client,
            top_k_final=4,
            expand_neighbors=False,
            owner_id=meeting.owner_id,
        )

        speaker_segs = [
            s
            for s in segments
            if s.speaker_name.strip().lower() == owner_lower
            or (len(owner_first) >= 3 and owner_first in s.speaker_name.strip().lower())
        ]
        if not speaker_segs and not retrieval.chunks:
            continue

        excerpt_lines = [
            f"[{s.start_ms}ms - {s.end_ms}ms] {s.speaker_name}: {s.text}" for s in speaker_segs
        ]
        for rc in retrieval.chunks:
            if any(
                owner_lower in sn.lower() or (len(owner_first) >= 3 and owner_first in sn.lower())
                for sn in rc.chunk.speaker_names
            ):
                excerpt_lines.append(f"[{rc.chunk.start_ms}ms] {rc.chunk.text}")

        if not excerpt_lines:
            continue

        judge_prompt = (
            f"Commitment owner: {comm.owner_name}\n"
            f"Original commitment: {comm.text}\n"
            f"Original quote: {comm.quote}\n\n"
            f"New meeting excerpts:\n" + "\n".join(dict.fromkeys(excerpt_lines))
        )
        try:
            verdict = await client.generate_json(
                prompt=judge_prompt,
                schema=CommitmentJudgeOutput,
                system_prompt=_JUDGE_SYSTEM_PROMPT,
            )
        except Exception as exc:
            from app.clients.llm import MockLLMClient

            logger.warning("Commitment judge LLM fallback for commitment_id=%s (%s)", comm.id, exc)
            verdict = await MockLLMClient().generate_json(
                prompt=judge_prompt,
                schema=CommitmentJudgeOutput,
                system_prompt=_JUDGE_SYSTEM_PROMPT,
            )
        if verdict.outcome == "done":
            comm.status = CommitmentStatus.DONE
            comm.resolved_in_meeting_id = meeting.id
            ts = (
                verdict.timestamp_ms
                if verdict.timestamp_ms is not None
                else speaker_segs[0].start_ms
            )
            comm.resolved_segment_id = _nearest_segment_id(speaker_segs or segments, ts)
            updated.append(comm)

    if updated:
        db.commit()
        for c in updated:
            db.refresh(c)
        logger.info(
            "Resolved %d prior commitments in meeting_id=%s",
            len(updated),
            meeting.id,
        )
    return updated


def mark_overdue_commitments(db: Session, today: date | None = None) -> int:
    """Mark open commitments past their due_date as overdue."""
    ref_today = today or datetime.now(UTC).date()
    rows = list(
        db.scalars(
            select(Commitment).where(
                Commitment.status == CommitmentStatus.OPEN,
                Commitment.due_date.is_not(None),
                Commitment.due_date < ref_today,
            )
        ).all()
    )
    for row in rows:
        row.status = CommitmentStatus.OVERDUE
    if rows:
        db.commit()
    return len(rows)


def get_pending_commitments_for_participant(
    db: Session,
    owner_id: uuid.UUID,
    participant_name: str,
    exclude_meeting_id: uuid.UUID | None = None,
) -> list[tuple[Commitment, Meeting]]:
    """Return open/overdue prior commitments for a participant within owner_id's workspace."""
    p_lower = participant_name.strip().lower()
    p_first = p_lower.split()[0] if p_lower else ""

    stmt = (
        select(Commitment, Meeting)
        .join(Meeting, Meeting.id == Commitment.meeting_id)
        .where(
            Meeting.owner_id == owner_id,
            Commitment.status.in_([CommitmentStatus.OPEN, CommitmentStatus.OVERDUE]),
        )
        .order_by(Commitment.due_date.asc().nullslast(), Commitment.created_at.desc())
    )
    if exclude_meeting_id is not None:
        stmt = stmt.where(Commitment.meeting_id != exclude_meeting_id)

    matches: list[tuple[Commitment, Meeting]] = []
    for comm, src_meeting in db.execute(stmt).all():
        c_owner = comm.owner_name.strip().lower()
        if c_owner == p_lower or (len(p_first) >= 3 and p_first in c_owner):
            matches.append((comm, src_meeting))
    return matches


def get_meeting_brief(db: Session, meeting: Meeting) -> MeetingBriefResponse:
    """Build pre-meeting brief of open/overdue commitments for this meeting's participants."""
    participants = list(
        db.scalars(select(Participant).where(Participant.meeting_id == meeting.id)).all()
    )
    seen_ids: set[uuid.UUID] = set()
    items: list[MeetingBriefCommitment] = []

    for p in participants:
        for comm, src_meeting in get_pending_commitments_for_participant(
            db,
            owner_id=meeting.owner_id,
            participant_name=p.display_name,
            exclude_meeting_id=meeting.id,
        ):
            if comm.id in seen_ids:
                continue
            seen_ids.add(comm.id)
            items.append(
                MeetingBriefCommitment(
                    id=comm.id,
                    owner_name=comm.owner_name,
                    text=comm.text,
                    quote=comm.quote,
                    promised_at_ms=comm.promised_at_ms,
                    due_date=comm.due_date,
                    status=comm.status,
                    source_meeting_id=src_meeting.id,
                    source_meeting_title=src_meeting.title,
                    source_meeting_date=src_meeting.started_at or src_meeting.created_at,
                )
            )

    return MeetingBriefResponse(
        meeting_id=meeting.id,
        meeting_title=meeting.title,
        commitments=items,
    )


def enrich_commitment_reads(db: Session, rows: list[Commitment]) -> list[CommitmentRead]:
    """Attach source and resolved meeting metadata to Commitment rows."""
    if not rows:
        return []
    m_ids = {r.meeting_id for r in rows} | {
        r.resolved_in_meeting_id for r in rows if r.resolved_in_meeting_id is not None
    }
    meetings = {m.id: m for m in db.scalars(select(Meeting).where(Meeting.id.in_(m_ids))).all()}

    results: list[CommitmentRead] = []
    for r in rows:
        item = CommitmentRead.model_validate(r)
        src = meetings.get(r.meeting_id)
        if src is not None:
            item.meeting_title = src.title
            item.meeting_date = src.started_at or src.created_at
        if r.resolved_in_meeting_id is not None:
            res_m = meetings.get(r.resolved_in_meeting_id)
            if res_m is not None:
                item.resolved_meeting_title = res_m.title
        results.append(item)
    return results


def is_commitment_chat_question(question: str) -> bool:
    """Return True if the user question asks about promises or commitments."""
    lowered = question.lower()
    return any(
        kw in lowered for kw in ("promise", "promised", "commitment", "commitments", "overdue")
    )


def answer_commitment_chat_question(
    db: Session,
    owner_id: uuid.UUID,
    question: str,
) -> GeneratedAnswer:
    """Query the commitments table first and return a cited answer."""
    lowered = question.lower()
    stmt = (
        select(Commitment, Meeting)
        .join(Meeting, Meeting.id == Commitment.meeting_id)
        .where(Meeting.owner_id == owner_id)
        .order_by(Commitment.created_at.desc())
    )

    if "overdue" in lowered:
        stmt = stmt.where(Commitment.status == CommitmentStatus.OVERDUE)
    elif "done" in lowered or "completed" in lowered or "fulfilled" in lowered:
        stmt = stmt.where(Commitment.status == CommitmentStatus.DONE)
    elif "open" in lowered or "pending" in lowered:
        stmt = stmt.where(Commitment.status.in_([CommitmentStatus.OPEN, CommitmentStatus.OVERDUE]))

    all_rows = list(db.execute(stmt).all())

    # Optional person filter extracted from question tokens
    words = [
        w
        for w in re.findall(r"[A-Za-z]{3,}", question)
        if w.lower()
        not in {
            "what",
            "did",
            "who",
            "which",
            "when",
            "where",
            "promise",
            "promised",
            "commitment",
            "commitments",
            "overdue",
            "open",
            "pending",
            "last",
            "week",
            "today",
            "yesterday",
            "about",
            "from",
            "the",
            "are",
            "were",
            "have",
        }
    ]
    person_filtered = [
        (c, m) for c, m in all_rows if any(w.lower() in c.owner_name.lower() for w in words)
    ]
    matches = person_filtered if person_filtered else all_rows

    if not matches:
        return GeneratedAnswer(
            answer="No matching commitments were found in your meetings.",
            citations=[],
            retrieval_debug={"commitment_intent": True, "matches": 0},
        )

    lines: list[str] = []
    citations: list[CitationItem] = []
    for comm, src_meeting in matches[:10]:
        label = format_citation_label(src_meeting.title, comm.owner_name, comm.promised_at_ms)
        due_str = f" (due {comm.due_date.isoformat()})" if comm.due_date else ""
        lines.append(f"- **{comm.owner_name}** [{comm.status.value}]{due_str}: {comm.text} {label}")
        citations.append(
            CitationItem(
                meeting_id=src_meeting.id,
                meeting_title=src_meeting.title,
                segment_ids=[comm.source_segment_id] if comm.source_segment_id else [],
                speaker=comm.owner_name,
                start_ms=comm.promised_at_ms,
                end_ms=comm.promised_at_ms + 3000,
                quote=comm.quote,
            )
        )

    return GeneratedAnswer(
        answer="Here are the tracked commitments:\n\n" + "\n".join(lines),
        citations=citations,
        retrieval_debug={"commitment_intent": True, "matches": len(matches)},
    )
