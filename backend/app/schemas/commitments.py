from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import CommitmentStatus


class ExtractedCommitmentItem(BaseModel):
    """Single structured commitment returned by the extraction LLM."""

    owner_name: str
    text: str
    quote: str
    promised_at_ms: int = 0
    due_phrase: str | None = None
    due_date: date | None = None
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)


class CommitmentExtractionOutput(BaseModel):
    """Structured LLM output for transcript commitment extraction."""

    commitments: list[ExtractedCommitmentItem] = Field(default_factory=list)


class CommitmentJudgeOutput(BaseModel):
    """Structured LLM judge output for cross-meeting commitment follow-up."""

    outcome: Literal["done", "in_progress", "not_mentioned"]
    evidence_quote: str | None = None
    timestamp_ms: int | None = None


class CommitmentRead(BaseModel):
    """Serialized commitment returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    meeting_id: uuid.UUID
    meeting_title: str | None = None
    meeting_date: datetime | None = None
    speaker_participant_id: uuid.UUID | None = None
    owner_name: str
    text: str
    quote: str
    source_segment_id: uuid.UUID | None = None
    promised_at_ms: int
    due_date: date | None = None
    status: CommitmentStatus
    resolved_in_meeting_id: uuid.UUID | None = None
    resolved_meeting_title: str | None = None
    resolved_segment_id: uuid.UUID | None = None
    action_item_id: uuid.UUID | None = None
    confidence: float
    created_at: datetime
    updated_at: datetime


class CommitmentUpdate(BaseModel):
    """Partial update for manually marking a commitment status."""

    status: CommitmentStatus


class MeetingBriefCommitment(BaseModel):
    """Open or overdue prior commitment surfaced in a pre-meeting brief."""

    id: uuid.UUID
    owner_name: str
    text: str
    quote: str
    promised_at_ms: int
    due_date: date | None = None
    status: CommitmentStatus
    source_meeting_id: uuid.UUID
    source_meeting_title: str
    source_meeting_date: datetime


class MeetingBriefResponse(BaseModel):
    """Pre-meeting brief listing pending/overdue commitments for meeting participants."""

    meeting_id: uuid.UUID
    meeting_title: str
    commitments: list[MeetingBriefCommitment] = Field(default_factory=list)
