from __future__ import annotations

import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.features import Soundbite
from app.models.meeting import Meeting, TranscriptSegment


def create_soundbite(
    db: Session,
    meeting: Meeting,
    start_ms: int,
    end_ms: int,
    title: str | None = None,
) -> Soundbite:
    """Create a shareable soundbite clip for [start_ms, end_ms] in a meeting."""
    segs = list(
        db.scalars(
            select(TranscriptSegment)
            .where(
                TranscriptSegment.meeting_id == meeting.id,
                TranscriptSegment.end_ms >= start_ms,
                TranscriptSegment.start_ms <= end_ms,
            )
            .order_by(TranscriptSegment.start_ms.asc())
        ).all()
    )

    speakers: list[str] = []
    lines: list[str] = []
    for s in segs:
        if s.speaker_name not in speakers:
            speakers.append(s.speaker_name)
        lines.append(f"{s.speaker_name}: {s.text}")

    clip_text = "\n".join(lines) if lines else "No transcript text in selected range."
    token = secrets.token_urlsafe(12)
    clip = Soundbite(
        meeting_id=meeting.id,
        share_token=token,
        title=title or f"Clip from {meeting.title}",
        start_ms=start_ms,
        end_ms=end_ms,
        speaker_names=speakers,
        text=clip_text,
        audio_url=meeting.audio_url,
    )
    db.add(clip)
    db.commit()
    db.refresh(clip)
    return clip


def get_soundbite_by_token(db: Session, share_token: str) -> Soundbite | None:
    """Fetch a public soundbite by its share token."""
    return db.scalar(select(Soundbite).where(Soundbite.share_token == share_token))
