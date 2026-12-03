from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class MessagingClientBase(ABC):
    """Abstract interface for chat bot messaging providers (Telegram, Slack)."""

    @abstractmethod
    async def send_message(self, chat_id: str, text: str) -> bool:
        """Send a message to a user/channel chat ID."""


class TelegramMessagingClient(MessagingClientBase):
    """Telegram Bot API client."""

    def __init__(self, bot_token: str | None = None, timeout_sec: float = 10.0) -> None:
        settings = get_settings()
        self.bot_token = bot_token if bot_token is not None else settings.TELEGRAM_BOT_TOKEN
        self.timeout_sec = timeout_sec

    async def send_message(self, chat_id: str, text: str) -> bool:
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            for attempt in range(3):
                try:
                    resp = await client.post(url, json={"chat_id": chat_id, "text": text})
                    if resp.status_code in _RETRYABLE_STATUS_CODES and attempt < 2:
                        await asyncio.sleep(0.5 * (2**attempt))
                        continue
                    resp.raise_for_status()
                    return True
                except (httpx.TimeoutException, httpx.TransportError):
                    if attempt < 2:
                        await asyncio.sleep(0.5 * (2**attempt))
                        continue
                    raise
        return False


class MockMessagingClient(MessagingClientBase):
    """In-memory mock messaging client for tests and MOCK_MODE."""

    def __init__(self) -> None:
        self.sent_messages: list[tuple[str, str]] = []

    async def send_message(self, chat_id: str, text: str) -> bool:
        self.sent_messages.append((chat_id, text))
        logger.info("MockMessagingClient -> chat_id=%s len=%d", chat_id, len(text))
        return True


def get_messaging_client(provider: str = "telegram") -> MessagingClientBase:
    """Return MockMessagingClient in MOCK_MODE, else provider client."""
    settings = get_settings()
    if settings.MOCK_MODE or not settings.TELEGRAM_BOT_TOKEN:
        return MockMessagingClient()
    if provider == "telegram":
        return TelegramMessagingClient()
    return MockMessagingClient()
