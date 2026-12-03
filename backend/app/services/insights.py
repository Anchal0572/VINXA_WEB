from __future__ import annotations

import uuid
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.clients.llm import LLMClientBase, get_llm_client
from app.core.logging import get_logger
from app.models.enums import ActionItemStatus, MeetingStatus, SpeakerSource
from app.models.intelligence import ActionItem, Summary
from app.models.meeting import Meeting, Participant, TranscriptSegment
from app.schemas.insights import MeetingInsightsOutput
from app.services.transcript.turns import TurnInput, merge_segments_into_turns

logger = get_logger(__name__)

_SYSTEM_PROMPT = """You are VINXA, an enterprise meeting intelligence assistant.
Rules:
1. Use ONLY information explicitly stated in the provided transcript.
2. NEVER invent owners, due dates, numbers, or decisions not present in the transcript.
3. Keep `tldr` to at most 3 concise sentences.
4. Every action item MUST include a verbatim `source_quote` and `timestamp_ms` from the transcript.
5. If an owner or commitment is ambiguous or low-confidence, set `uncertain: true`.
"""


def format_transcript_for_llm(segments: list[TranscriptSegment]) -> str:
    """Format transcript segments into speaker-labelled turns with millisecond timestamps."""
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
    lines = [
        f"[{t.start_ms}ms - {t.end_ms}ms] {t.speaker_name}: {t.text}"
        for t in turns
    ]
    return "\n".join(lines)


def _split_into_sections(text: str, max_chars: int) -> list[str]:
    """Split transcript text into line-aligned sections under max_chars."""
    if len(text) <= max_chars:
        return [text]
    sections: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in text.splitlines():
        if current and current_len + len(line) + 1 > max_chars:
            sections.append("\n".join(current))
            current = [line]
            current_len = len(line)
        else:
            current.append(line)
            current_len += len(line) + 1
    if current:
        sections.append("\n".join(current))
    return sections


def match_owner_participant(
    owner_name: str,
    participants: list[Participant],
    threshold: float = 0.65,
) -> Participant | None:
    """Fuzzy match an extracted owner_name against meeting participants."""
    target = owner_name.strip().lower()
    if not target:
        return None

    best_match: Participant | None = None
    best_score = 0.0

    for p in participants:
        cand = p.display_name.strip().lower()
        if cand == target:
            return p
        # First-name / prefix boost
        if cand.startswith(target + " ") or target in cand.split():
            score = 0.90
        else:
            score = SequenceMatcher(None, target, cand).ratio()
        if score > best_score:
            best_score = score
            best_match = p

    return best_match if best_score >= threshold else None


def _find_closest_segment_id(
    timestamp_ms: int,
    segments: list[TranscriptSegment],
) -> uuid.UUID | None:
    if not segments:
        return None
    closest = min(segments, key=lambda s: abs(s.start_ms - timestamp_ms))
    return closest.id


async def generate_meeting_insights(
    db: Session,
    meeting: Meeting,
    llm_client: LLMClientBase | None = None,
    max_chars_per_chunk: int = 12000,
) -> tuple[Summary, list[ActionItem]]:
    """Generate structured summary & action items for a meeting and persist to Postgres."""
    client = llm_client or get_llm_client()

    segments = list(
        db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.meeting_id == meeting.id)
            .order_by(TranscriptSegment.start_ms.asc())
        ).all()
    )
    participants = list(
        db.scalars(select(Participant).where(Participant.meeting_id == meeting.id)).all()
    )

    transcript_text = format_transcript_for_llm(segments)
    if not transcript_text:
        transcript_text = f"[0ms - 0ms] System: Empty transcript for meeting {meeting.title}."

    from app.models.user import User
    from app.services.health_score import compute_detailed_health_score
    from app.services.multilingual import build_language_instruction
    from app.services.pii import redact_pii_text, should_redact_pii
    from app.services.unanswered_questions import detect_unanswered_questions

    redact_enabled, _ = should_redact_pii(db, meeting)
    if redact_enabled:
        transcript_text = redact_pii_text(transcript_text)

    owner = db.get(User, meeting.owner_id)
    target_lang = (owner.output_language if owner else None) or meeting.language or "en"
    lang_instruction = build_language_instruction(target_lang)
    effective_system_prompt = f"{_SYSTEM_PROMPT}\n\nOutput language rule: {lang_instruction}"

    sections = _split_into_sections(transcript_text, max_chars=max_chars_per_chunk)
    if len(sections) > 1:
        logger.info(
            "Running map-reduce summarization for meeting_id=%s (%d sections)",
            meeting.id,
            len(sections),
        )
        section_summaries: list[str] = []
        for idx, section in enumerate(sections, start=1):
            sec_prompt = (
                f"Summarize this meeting section ({idx}/{len(sections)}) preserving "
                "all speaker names, millisecond timestamps, decisions, and action items:\n\n"
                f"{section}"
            )
            sec_summary = await client.generate_text(sec_prompt, system_prompt=effective_system_prompt)
            section_summaries.append(f"--- Section {idx} ---\n{sec_summary}")
        reduce_input = "\n\n".join(section_summaries)
        final_prompt = (
            "Combine these section summaries into the final structured meeting insights JSON:\n\n"
            f"{reduce_input}"
        )
    else:
        final_prompt = (
            "Analyze the following speaker-labelled meeting transcript and extract structured "
            "insights JSON:\n\n"
            f"{transcript_text}"
        )

    try:
        insights = await client.generate_json(
            prompt=final_prompt,
            schema=MeetingInsightsOutput,
            system_prompt=effective_system_prompt,
        )
    except Exception as exc:
        from app.clients.llm import MockLLMClient

        logger.warning(
            "Insights LLM call failed for meeting_id=%s (%s); falling back to MockLLMClient",
            meeting.id,
            exc,
        )
        insights = await MockLLMClient().generate_json(
            prompt=final_prompt,
            schema=MeetingInsightsOutput,
            system_prompt=effective_system_prompt,
        )

    unanswered = detect_unanswered_questions(db, meeting)
    if redact_enabled:
        for uq in unanswered:
            uq["quote"] = redact_pii_text(str(uq.get("quote", "")))

    # Upsert Summary
    summary = db.scalar(select(Summary).where(Summary.meeting_id == meeting.id))
    detailed_payload: dict[str, Any] = {
        "key_points": [kp.model_dump(mode="json") for kp in insights.key_points],
        "open_questions": insights.open_questions,
        "unanswered_questions": unanswered,
        "risks_or_blockers": insights.risks_or_blockers,
    }
    topics_payload = [t.model_dump(mode="json") for t in insights.topics]
    decisions_payload = [d.model_dump(mode="json") for d in insights.decisions]
    sentiment_payload = insights.sentiment.model_dump(mode="json")

    if summary is None:
        summary = Summary(
            meeting_id=meeting.id,
            tldr=insights.tldr,
            detailed=detailed_payload,
            topics=topics_payload,
            decisions=decisions_payload,
            sentiment=sentiment_payload,
        )
        db.add(summary)
    else:
        summary.tldr = insights.tldr
        summary.detailed = detailed_payload
        summary.topics = topics_payload
        summary.decisions = decisions_payload
        summary.sentiment = sentiment_payload

    # Replace ActionItems for this meeting
    db.execute(delete(ActionItem).where(ActionItem.meeting_id == meeting.id))
    created_items: list[ActionItem] = []
    for item in insights.action_items:
        matched_participant = match_owner_participant(item.owner_name, participants)
        seg_id = _find_closest_segment_id(item.timestamp_ms, segments)
        action_item = ActionItem(
            meeting_id=meeting.id,
            owner_participant_id=matched_participant.id if matched_participant else None,
            owner_name=matched_participant.display_name
            if matched_participant
            else item.owner_name,
            description=item.description,
            due_date=item.due_date,
            priority=item.priority,
            status=ActionItemStatus.OPEN,
            source_segment_id=seg_id,
        )
        db.add(action_item)
        created_items.append(action_item)

    meeting.status = MeetingStatus.COMPLETED
    db.commit()
    db.refresh(summary)
    for ai in created_items:
        db.refresh(ai)
    compute_detailed_health_score(db, meeting)
    return summary, created_items
