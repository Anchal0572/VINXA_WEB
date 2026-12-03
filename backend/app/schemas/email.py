from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class EmailLogRead(BaseModel):
    """API response schema for an email draft or sent log."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    meeting_id: uuid.UUID
    participant_id: uuid.UUID | None
    to_email: str
    subject: str
    body_html: str
    status: str
    provider_message_id: str | None
    sent_at: datetime | None
    created_at: datetime
    updated_at: datetime


class EmailDraftUpdate(BaseModel):
    """Request schema to edit an email draft before sending."""

    subject: str | None = None
    body_html: str | None = None
    to_email: str | None = None


class EmailSendRequest(BaseModel):
    """Request schema to send all or selected email drafts for a meeting."""

    email_ids: list[uuid.UUID] = Field(default_factory=list)


class EmailSendSummaryResponse(BaseModel):
    """Response summarizing sent and failed email counts."""

    sent_count: int
    failed_count: int
    emails: list[EmailLogRead]
