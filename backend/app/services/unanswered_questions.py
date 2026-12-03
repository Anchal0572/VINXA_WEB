from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.meeting import Meeting, TranscriptSegment

_QUESTION_STARTERS = (
    "what ",
    "why ",
    "how ",
    "when ",
    "who ",
    "where ",
    "which ",
    "should we",
    "can we",
    "could we",
    "do we",
    "did we",
    "is there",
    "are we",
    "kya ",
    "kab ",
    "kaise ",
    "kaun ",
)

_STOPWORDS = {
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "how",
    "should",
    "could",
    "would",
    "will",
    "this",
    "that",
    "with",
    "from",
    "about",
    "have",
    "there",
    "their",
    "they",
    "been",
    "into",
    "kya",
    "kab",
    "kaise",
    "hai",
    "hain",
}


def is_question_text(text: str) -> bool:
    """Detect whether an utterance asks a question."""
    cleaned = text.strip()
    if not cleaned:
        return False
    if "?" in cleaned:
        return True
    lowered = cleaned.lower()
    return any(lowered.startswith(prefix) for prefix in _QUESTION_STARTERS)


def _content_tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]{3,}", text.lower()) if t not in _STOPWORDS}


def detect_unanswered_questions(db: Session, meeting: Meeting) -> list[dict[str, Any]]:
    """Detect questions in the meeting transcript that were not answered in later segments."""
    segments = list(
        db.scalars(
            select(TranscriptSegment)
            .where(
                TranscriptSegment.meeting_id == meeting.id,
                TranscriptSegment.is_final.is_(True),
            )
            .order_by(TranscriptSegment.start_ms.asc(), TranscriptSegment.end_ms.asc())
        ).all()
    )
    if not segments:
        return []

    unanswered: list[dict[str, Any]] = []
    for idx, seg in enumerate(segments):
        if not is_question_text(seg.text):
            continue

        q_tokens = _content_tokens(seg.text)
        answered = False
        # Look ahead at the next up to 6 segments for a response from another speaker
        for later in segments[idx + 1 : idx + 7]:
            if later.speaker_name.strip().lower() == seg.speaker_name.strip().lower():
                continue
            if is_question_text(later.text) and len(later.text.split()) <= 8:
                continue
            later_tokens = _content_tokens(later.text)
            overlap = len(q_tokens & later_tokens) if q_tokens else 0
            if overlap >= 1 or (
                not q_tokens
                and any(
                    w in later.text.lower() for w in ("yes", "no", "haan", "nahi", "sure", "done")
                )
            ):
                answered = True
                break

        if not answered:
            unanswered.append(
                {
                    "asker": seg.speaker_name,
                    "timestamp_ms": seg.start_ms,
                    "quote": seg.text.strip(),
                    "segment_id": str(seg.id),
                }
            )

    return unanswered
