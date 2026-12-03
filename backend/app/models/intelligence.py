from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Computed,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import get_settings
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import ActionItemStatus, CommitmentStatus

if TYPE_CHECKING:
    from app.models.meeting import Meeting, Participant

_EMBEDDING_DIM = get_settings().EMBEDDING_DIM


def _action_status_values(enum_cls: type[ActionItemStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class Summary(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Structured AI-generated summary for a completed meeting."""

    __tablename__ = "summaries"

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("meetings.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    tldr: Mapped[str] = mapped_column(Text, nullable=False)
    detailed: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(JSONB, nullable=True)
    topics: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    decisions: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    sentiment: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    meeting: Mapped[Meeting] = relationship(back_populates="summary")


class ActionItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Action item extracted from a meeting."""

    __tablename__ = "action_items"

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("meetings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    owner_participant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("participants.id", ondelete="SET NULL"),
        nullable=True,
    )
    owner_name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    priority: Mapped[str] = mapped_column(String(32), default="medium", nullable=False)
    status: Mapped[ActionItemStatus] = mapped_column(
        Enum(ActionItemStatus, name="action_item_status", values_callable=_action_status_values),
        default=ActionItemStatus.OPEN,
        nullable=False,
    )
    source_segment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("transcript_segments.id", ondelete="SET NULL"),
        nullable=True,
    )
    last_reminded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    meeting: Mapped[Meeting] = relationship(back_populates="action_items")
    owner_participant: Mapped[Participant | None] = relationship(back_populates="action_items")


class Chunk(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Speaker-aware transcript chunk with dense vector and full-text search tsvector."""

    __tablename__ = "chunks"
    __table_args__ = (
        Index("ix_chunks_meeting_start_ms", "meeting_id", "start_ms"),
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_tsv_gin", "tsv", postgresql_using="gin"),
    )

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("meetings.id", ondelete="CASCADE"),
        nullable=False,
    )
    segment_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)),
        default=list,
        nullable=False,
    )
    speaker_names: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        default=list,
        nullable=False,
    )
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(_EMBEDDING_DIM), nullable=True)
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english', coalesce(text, ''))", persisted=True),
        nullable=False,
    )
    token_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    meeting: Mapped[Meeting] = relationship(back_populates="chunks")


def _commitment_status_values(enum_cls: type[CommitmentStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class MeetingSummaryEmbedding(TimestampMixin, Base):
    """Embedding of a meeting summary for summary-first RAG retrieval."""

    __tablename__ = "meeting_summaries_embeddings"

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("meetings.id", ondelete="CASCADE"),
        primary_key=True,
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(_EMBEDDING_DIM), nullable=False)

    meeting: Mapped[Meeting] = relationship(back_populates="summary_embedding")


class Commitment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Cross-meeting promise or commitment made by a participant."""

    __tablename__ = "commitments"
    __table_args__ = (
        Index("ix_commitments_meeting_status", "meeting_id", "status"),
        Index("ix_commitments_status_due", "status", "due_date"),
        Index("ix_commitments_owner_name", "owner_name"),
    )

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("meetings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    speaker_participant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("participants.id", ondelete="SET NULL"),
        nullable=True,
    )
    owner_name: Mapped[str] = mapped_column(String(255), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    source_segment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("transcript_segments.id", ondelete="SET NULL"),
        nullable=True,
    )
    promised_at_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[CommitmentStatus] = mapped_column(
        Enum(CommitmentStatus, name="commitment_status", values_callable=_commitment_status_values),
        default=CommitmentStatus.OPEN,
        nullable=False,
    )
    resolved_in_meeting_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("meetings.id", ondelete="SET NULL"),
        nullable=True,
    )
    resolved_segment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("transcript_segments.id", ondelete="SET NULL"),
        nullable=True,
    )
    action_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("action_items.id", ondelete="SET NULL"),
        nullable=True,
    )
    confidence: Mapped[float] = mapped_column(Float, default=0.8, nullable=False)
