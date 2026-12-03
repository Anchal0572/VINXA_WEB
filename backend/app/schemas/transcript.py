from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel

from app.models.enums import SpeakerSource


class TranscriptItem(BaseModel):
    """Single transcript segment or merged turn returned by GET /transcript."""

    id: uuid.UUID | None = None
    segment_ids: list[uuid.UUID] = []
    speaker_name: str
    speaker_source: SpeakerSource
    speaker_confidence: float
    start_ms: int
    end_ms: int
    text: str
    is_overlap: bool = False
    overlap_group_id: uuid.UUID | None = None
    overlap_type: str | None = None
    is_final: bool = True


class TranscriptPageResponse(BaseModel):
    """Paginated transcript response."""

    meeting_id: uuid.UUID
    mode: str
    total: int
    limit: int
    offset: int
    items: list[TranscriptItem]
    overlap_groups: list[dict[str, Any]] = []


class MeetingStatsResponse(BaseModel):
    """Meeting speaking and overlap analytics."""

    meeting_id: uuid.UUID
    stats: dict[str, Any]
