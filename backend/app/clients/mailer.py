from __future__ import annotations

import asyncio
import uuid
from abc import ABC, abstractmethod
from pathlib import Path

import httpx
from pydantic import BaseModel

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class EmailSendResult(BaseModel):
    """Result returned by a mailer provider after sending an email."""

    provider_message_id: str
    status: str = "sent"


class MailerClientBase(ABC):
    """Abstract interface for transactional email providers."""

    @abstractmethod
    async def send_email(
        self,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        from_email: str | None = None,
        attachments: list[dict[str, str]] | None = None,
    ) -> EmailSendResult:
        """Send an email and return the provider message ID."""


class ResendMailerClient(MailerClientBase):
    """Resend REST API email client with exponential backoff retries."""

    def __init__(
        self,
        api_key: str | None = None,
        mail_from: str | None = None,
        timeout_sec: float = 15.0,
        max_retries: int = 3,
    ) -> None:
        settings = get_settings()
        self.api_key = api_key if api_key is not None else settings.RESEND_API_KEY
        self.mail_from = mail_from or settings.MAIL_FROM
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries

    async def send_email(
        self,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        from_email: str | None = None,
        attachments: list[dict[str, str]] | None = None,
    ) -> EmailSendResult:
        """Send an email via Resend /emails API."""
        payload: dict[str, object] = {
            "from": from_email or self.mail_from,
            "to": [to_email],
            "subject": subject,
            "html": html_body,
            "text": text_body,
        }
        if attachments:
            payload["attachments"] = attachments
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        last_exc: Exception | None = None
        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            for attempt in range(self.max_retries + 1):
                try:
                    resp = await client.post(
                        "https://api.resend.com/emails",
                        headers=headers,
                        json=payload,
                    )
                    if resp.status_code in _RETRYABLE_STATUS_CODES and attempt < self.max_retries:
                        await asyncio.sleep(0.5 * (2**attempt))
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    return EmailSendResult(provider_message_id=str(data["id"]), status="sent")
                except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
                    last_exc = exc
                    if attempt < self.max_retries and (
                        not isinstance(exc, httpx.HTTPStatusError)
                        or exc.response.status_code in _RETRYABLE_STATUS_CODES
                    ):
                        await asyncio.sleep(0.5 * (2**attempt))
                        continue
                    raise
        assert last_exc is not None
        raise last_exc


class MockMailerClient(MailerClientBase):
    """Mock mailer that writes rendered HTML & text emails to /tmp/emails."""

    def __init__(self, output_dir: Path | None = None) -> None:
        self.output_dir = output_dir or Path("/tmp/emails")

    async def send_email(
        self,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        from_email: str | None = None,
        attachments: list[dict[str, str]] | None = None,
    ) -> EmailSendResult:
        """Persist email HTML and text files to /tmp/emails and return a mock ID."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        msg_id = f"mock-email-{uuid.uuid4().hex[:12]}"
        safe_recipient = to_email.replace("@", "_at_").replace("/", "_")
        html_path = self.output_dir / f"{msg_id}_{safe_recipient}.html"
        txt_path = self.output_dir / f"{msg_id}_{safe_recipient}.txt"
        html_path.write_text(html_body, encoding="utf-8")
        txt_path.write_text(text_body, encoding="utf-8")
        logger.info("MockMailer wrote email to %s", html_path)
        return EmailSendResult(provider_message_id=msg_id, status="sent")


def get_mailer_client() -> MailerClientBase:
    """Return MockMailerClient when MOCK_MODE=true, else ResendMailerClient."""
    if get_settings().MOCK_MODE:
        return MockMailerClient()
    return ResendMailerClient()
