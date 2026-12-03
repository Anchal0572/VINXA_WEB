from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, DateTime, Enum, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import MeetingPlatform, MeetingStatus, SpeakerSource

if TYPE_CHECKING:
    from app.models.communication import EmailLog
    from app.models.intelligence import ActionItem, Chunk, MeetingSummaryEmbedding, Summary
    from app.models.user import User


def _enum_values(enum_cls: type[MeetingPlatform | MeetingStatus | SpeakerSource]) -> list[str]:
    return [member.value for member in enum_cls]


class Meeting(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A recorded or scheduled video meeting."""

    __tablename__ = "meetings"

    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    platform: Mapped[MeetingPlatform] = mapped_column(
        Enum(MeetingPlatform, name="meeting_platform", values_callable=_enum_values),
        default=MeetingPlatform.OTHER,
        nullable=False,
    )
    meeting_url: Mapped[str] = mapped_column(Text, nullable=False)
    recall_bot_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    status: Mapped[MeetingStatus] = mapped_column(
        Enum(MeetingStatus, name="meeting_status", values_callable=_enum_values),
        default=MeetingStatus.SCHEDULED,
        nullable=False,
        index=True,
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)
    language: Mapped[str | None] = mapped_column(String(32), nullable=True, default="en")
    audio_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    video_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_provider_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    meeting_stats: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    health: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    pii_redaction_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    pii_keep_original: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    owner: Mapped[User] = relationship(back_populates="meetings")
    participants: Mapped[list[Participant]] = relationship(
        back_populates="meeting",
        cascade="all, delete-orphan",
    )
    transcript_segments: Mapped[list[TranscriptSegment]] = relationship(
        back_populates="meeting",
        cascade="all, delete-orphan",
    )
    overlap_groups: Mapped[list[OverlapGroup]] = relationship(
        back_populates="meeting",
        cascade="all, delete-orphan",
    )
    summary: Mapped[Summary | None] = relationship(
        back_populates="meeting",
        uselist=False,
        cascade="all, delete-orphan",
    )
    action_items: Mapped[list[ActionItem]] = relationship(
        back_populates="meeting",
        cascade="all, delete-orphan",
    )
    chunks: Mapped[list[Chunk]] = relationship(
        back_populates="meeting",
        cascade="all, delete-orphan",
    )
    summary_embedding: Mapped[MeetingSummaryEmbedding | None] = relationship(
        back_populates="meeting",
        uselist=False,
        cascade="all, delete-orphan",
    )
    email_logs: Mapped[list[EmailLog]] = relationship(
        back_populates="meeting",
        cascade="all, delete-orphan",
    )


class Participant(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A participant in a meeting with diarization and identity mapping."""

    __tablename__ = "participants"
    __table_args__ = (
        Index(
            "ix_participants_display_name_trgm",
            "display_name",
            postgresql_using="gin",
            postgresql_ops={"display_name": "gin_trgm_ops"},
        ),
    )

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("meetings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    platform_participant_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    is_host: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    speaker_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    talk_time_sec: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    meeting: Mapped[Meeting] = relationship(back_populates="participants")
    transcript_segments: Mapped[list[TranscriptSegment]] = relationship(
        back_populates="participant"
    )
    action_items: Mapped[list[ActionItem]] = relationship(back_populates="owner_participant")
    email_logs: Mapped[list[EmailLog]] = relationship(back_populates="participant")


class OverlapGroup(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Group of overlapping transcript segments spoken simultaneously."""

    __tablename__ = "overlap_groups"

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("meetings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    overlap_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    participant_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)),
        default=list,
        nullable=False,
    )

    meeting: Mapped[Meeting] = relationship(back_populates="overlap_groups")
    segments: Mapped[list[TranscriptSegment]] = relationship(back_populates="overlap_group")


class TranscriptSegment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Normalized utterance segment with speaker attribution and overlap metadata."""

    __tablename__ = "transcript_segments"
    __table_args__ = (
        Index("ix_transcript_segments_meeting_start_ms", "meeting_id", "start_ms"),
    )

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("meetings.id", ondelete="CASCADE"),
        nullable=False,
    )
    participant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("participants.id", ondelete="SET NULL"),
        nullable=True,
    )
    speaker_name: Mapped[str] = mapped_column(String(255), nullable=False)
    speaker_source: Mapped[SpeakerSource] = mapped_column(
        Enum(SpeakerSource, name="speaker_source", values_callable=_enum_values),
        default=SpeakerSource.UNKNOWN,
        nullable=False,
    )
    speaker_confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    encrypted_original_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    words: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    is_overlap: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    overlap_group_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("overlap_groups.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_final: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    provider_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)

    meeting: Mapped[Meeting] = relationship(back_populates="transcript_segments")
    participant: Mapped[Participant | None] = relationship(back_populates="transcript_segments")
    overlap_group: Mapped[OverlapGroup | None] = relationship(back_populates="segments")
