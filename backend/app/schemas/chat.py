from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import ChatScope


class ChatSessionCreate(BaseModel):
    """Request schema to create a RAG chat session."""

    title: str = "New Chat"
    scope: ChatScope = ChatScope.ALL
    meeting_ids: list[uuid.UUID] = Field(default_factory=list)


class ChatMessageRead(BaseModel):
    """Single message in a chat session."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    session_id: uuid.UUID
    role: str
    content: str
    citations: list[dict[str, Any]] | None = None
    retrieval_debug: dict[str, Any] | None = None
    created_at: datetime


class ChatSessionRead(BaseModel):
    """Chat session metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    title: str
    scope: ChatScope
    meeting_ids: list[uuid.UUID]
    created_at: datetime
    updated_at: datetime


class ChatSessionDetail(ChatSessionRead):
    """Chat session with full message history."""

    messages: list[ChatMessageRead] = Field(default_factory=list)


class ChatMessageCreate(BaseModel):
    """User question sent to a chat session."""

    content: str


class SearchHit(BaseModel):
    """Single non-chat transcript search result with highlighted snippet."""

    meeting_id: uuid.UUID
    meeting_title: str
    chunk_id: uuid.UUID
    speaker_names: list[str]
    start_ms: int
    end_ms: int
    snippet: str
    score: float


class SearchResponse(BaseModel):
    """Response for POST /api/search?q=."""

    query: str
    total: int
    hits: list[SearchHit]
