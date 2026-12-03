from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import MeetingPlatform, MeetingStatus, SpeakerSource


class MeetingCreate(BaseModel):
    """Schema for creating a meeting."""

    owner_id: uuid.UUID
    title: str
    platform: MeetingPlatform = MeetingPlatform.OTHER
    meeting_url: str
    recall_bot_id: str | None = None
    status: MeetingStatus = MeetingStatus.SCHEDULED
    language: str | None = "auto"
    pii_redaction_enabled: bool | None = None
    pii_keep_original: bool | None = None
    started_at: datetime | None = None


class MeetingUpdate(BaseModel):
    """Schema for updating a meeting."""

    title: str | None = None
    status: MeetingStatus | None = None
    recall_bot_id: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    duration_sec: int | None = None
    audio_url: str | None = None
    video_url: str | None = None
    raw_provider_payload: dict[str, Any] | None = None
    health: dict[str, Any] | None = None
    language: str | None = None
    pii_redaction_enabled: bool | None = None
    pii_keep_original: bool | None = None


class MeetingRead(BaseModel):
    """Schema for reading a meeting."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    title: str
    platform: MeetingPlatform
    meeting_url: str
    recall_bot_id: str | None
    status: MeetingStatus
    started_at: datetime | None
    ended_at: datetime | None
    duration_sec: int | None
    language: str | None
    health: dict[str, Any] | None = None
    pii_redaction_enabled: bool | None = None
    pii_keep_original: bool | None = None
    audio_url: str | None = None
    video_url: str | None = None
    created_at: datetime
    updated_at: datetime


class ParticipantCreate(BaseModel):
    """Schema for creating a meeting participant."""

    meeting_id: uuid.UUID
    display_name: str
    platform_participant_id: str | None = None
    email: str | None = None
    is_host: bool = False
    speaker_label: str | None = None


class ParticipantRead(BaseModel):
    """Schema for reading a meeting participant."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    meeting_id: uuid.UUID
    platform_participant_id: str | None
    display_name: str
    email: str | None
    is_host: bool
    speaker_label: str | None
    talk_time_sec: float
    created_at: datetime


class TranscriptSegmentCreate(BaseModel):
    """Schema for inserting a normalized transcript segment."""

    meeting_id: uuid.UUID
    participant_id: uuid.UUID | None = None
    speaker_name: str
    speaker_source: SpeakerSource = SpeakerSource.UNKNOWN
    speaker_confidence: float = 0.0
    start_ms: int
    end_ms: int
    text: str
    words: list[dict[str, Any]] | None = None
    is_overlap: bool = False
    overlap_group_id: uuid.UUID | None = None
    is_final: bool = True
    provider_seq: int | None = None


class TranscriptSegmentRead(BaseModel):
    """Schema for reading a transcript segment."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    meeting_id: uuid.UUID
    participant_id: uuid.UUID | None
    speaker_name: str
    speaker_source: SpeakerSource
    speaker_confidence: float
    start_ms: int
    end_ms: int
    text: str
    is_overlap: bool
    overlap_group_id: uuid.UUID | None
    is_final: bool
    provider_seq: int | None


class ChunkCreate(BaseModel):
    """Schema for inserting an embedded transcript chunk."""

    meeting_id: uuid.UUID
    segment_ids: list[uuid.UUID] = Field(default_factory=list)
    speaker_names: list[str] = Field(default_factory=list)
    start_ms: int
    end_ms: int
    text: str
    embedding: list[float] | None = None
    token_count: int = 0


class ChunkRead(BaseModel):
    """Schema for reading a transcript chunk."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    meeting_id: uuid.UUID
    segment_ids: list[uuid.UUID]
    speaker_names: list[str]
    start_ms: int
    end_ms: int
    text: str
    token_count: int
    created_at: datetime
