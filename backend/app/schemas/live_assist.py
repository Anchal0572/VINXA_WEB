from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.services.rag.generator import CitationItem


class LiveCatchupOutput(BaseModel):
    """Structured LLM output for incremental live meeting catch-up."""

    bullets: list[str] = Field(default_factory=list)
    decisions_so_far: list[str] = Field(default_factory=list)
    current_topic: str = "General discussion"
    open_questions: list[str] = Field(default_factory=list)
    mentions_of_user: list[str] = Field(default_factory=list)


class LiveCatchupResponse(BaseModel):
    """API response for POST /api/meetings/{id}/catchup."""

    meeting_id: uuid.UUID
    bullets: list[str] = Field(default_factory=list)
    decisions_so_far: list[str] = Field(default_factory=list)
    current_topic: str
    open_questions: list[str] = Field(default_factory=list)
    mentions_of_user: list[str] = Field(default_factory=list)
    has_partial_segments: bool = False
    last_covered_ms: int = 0
    generated_at: datetime
    cache_hit: bool = False


class LiveAskRequest(BaseModel):
    """Request body for POST /api/meetings/{id}/live-ask."""

    question: str = Field(min_length=1, max_length=1000)


class LiveAskResponse(BaseModel):
    """API response for POST /api/meetings/{id}/live-ask."""

    meeting_id: uuid.UUID
    answer: str
    citations: list[CitationItem] = Field(default_factory=list)
    has_partial_citations: bool = False
    latency_ms: int = 0
    generated_at: datetime
