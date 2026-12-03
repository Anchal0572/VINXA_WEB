from __future__ import annotations

import uuid
from datetime import datetime

from typing import Literal

from pydantic import BaseModel


class CreateMeetingRequest(BaseModel):
    """API request body for creating a meeting and dispatching a Recall bot."""

    meeting_url: str
    title: str | None = None
    join_at: datetime | None = None
    owner_id: uuid.UUID | None = None
    language: Literal["auto", "en", "hi", "hinglish"] = "auto"
    pii_redaction_enabled: bool | None = None
    pii_keep_original: bool | None = None


class WebhookAckResponse(BaseModel):
    """Fast 200 acknowledgement returned to Recall.ai webhooks."""

    status: str
    event_id: str
    duplicate: bool = False
