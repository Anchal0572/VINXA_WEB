from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import ActionItemStatus


class KeyPointItem(BaseModel):
    """A key point extracted from the meeting with timestamp and speaker."""

    text: str
    speaker_name: str
    timestamp_ms: int


class TopicItem(BaseModel):
    """A topic segment spanning [start_ms, end_ms]."""

    title: str
    start_ms: int
    end_ms: int


class DecisionItem(BaseModel):
    """A decision made during the meeting."""

    text: str
    decided_by: str
    timestamp_ms: int


class ActionItemExtracted(BaseModel):
    """Structured action item extracted by the LLM."""

    description: str
    owner_name: str
    due_date: date | None = None
    priority: str = "medium"
    timestamp_ms: int
    source_quote: str
    uncertain: bool = False


class SpeakerSentiment(BaseModel):
    """Sentiment assessment for an individual speaker."""

    speaker_name: str
    sentiment: str
    score: float


class SentimentSummary(BaseModel):
    """Overall and per-speaker meeting sentiment."""

    overall: str
    score: float
    by_speaker: list[SpeakerSentiment] = Field(default_factory=list)


class MeetingInsightsOutput(BaseModel):
    """Validated JSON structure produced by the LLM for a meeting."""

    tldr: str
    key_points: list[KeyPointItem] = Field(default_factory=list)
    topics: list[TopicItem] = Field(default_factory=list)
    decisions: list[DecisionItem] = Field(default_factory=list)
    action_items: list[ActionItemExtracted] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    risks_or_blockers: list[str] = Field(default_factory=list)
    sentiment: SentimentSummary


class SummaryRead(BaseModel):
    """API response schema for a meeting summary."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    meeting_id: uuid.UUID
    tldr: str
    detailed: dict[str, Any] | list[Any] | None = None
    topics: list[Any] | None = None
    decisions: list[Any] | None = None
    sentiment: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime


class ActionItemRead(BaseModel):
    """API response schema for an action item."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    meeting_id: uuid.UUID
    owner_participant_id: uuid.UUID | None
    owner_name: str
    description: str
    due_date: date | None
    priority: str
    status: ActionItemStatus
    source_segment_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class ActionItemUpdate(BaseModel):
    """API request schema for updating an action item."""

    status: ActionItemStatus | None = None
    priority: str | None = None
    due_date: date | None = None
    owner_name: str | None = None
    description: str | None = None
