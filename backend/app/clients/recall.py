from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import time
import uuid
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class RecallBotResponse(BaseModel):
    """Typed representation of a Recall.ai bot resource."""

    id: str
    meeting_url: str | None = None
    bot_name: str | None = None
    status_changes: list[dict[str, Any]] = Field(default_factory=list)
    recordings: list[dict[str, Any]] = Field(default_factory=list)


class RecallRecordingUrls(BaseModel):
    """Pre-signed download URLs extracted from Recall media_shortcuts."""

    transcript_url: str | None = None
    participant_events_url: str | None = None
    speaker_timeline_url: str | None = None
    audio_url: str | None = None
    video_url: str | None = None


def verify_recall_webhook_signature(
    raw_body: bytes,
    headers: dict[str, str],
    secret: str,
    tolerance_sec: int = 300,
) -> bool:
    """Verify Svix / Recall webhook HMAC-SHA256 signature.

    Supports both `webhook-id`/`webhook-timestamp`/`webhook-signature` and
    legacy `svix-id`/`svix-timestamp`/`svix-signature` headers.
    """
    if not secret:
        return False

    lowered = {k.lower(): v for k, v in headers.items()}
    msg_id = lowered.get("webhook-id") or lowered.get("svix-id")
    timestamp = lowered.get("webhook-timestamp") or lowered.get("svix-timestamp")
    signature_header = lowered.get("webhook-signature") or lowered.get("svix-signature")

    if not msg_id or not timestamp or not signature_header:
        return False

    try:
        ts_int = int(timestamp)
    except ValueError:
        return False

    if abs(int(time.time()) - ts_int) > tolerance_sec:
        return False

    raw_secret = secret.removeprefix("whsec_")
    try:
        key_bytes = base64.b64decode(raw_secret)
    except Exception:
        key_bytes = secret.encode("utf-8")

    signed_content = f"{msg_id}.{timestamp}.".encode() + raw_body
    expected_sig = base64.b64encode(
        hmac.new(key_bytes, signed_content, hashlib.sha256).digest()
    ).decode("utf-8")

    for candidate in signature_header.split(" "):
        parts = candidate.strip().split(",", 1)
        if len(parts) == 2 and parts[0] == "v1" and hmac.compare_digest(parts[1], expected_sig):
            return True
    return False


def build_recall_signature_headers(raw_body: bytes, secret: str, msg_id: str) -> dict[str, str]:
    """Generate valid Svix/Recall signature headers (used by MockRecallClient & tests)."""
    timestamp = str(int(time.time()))
    raw_secret = secret.removeprefix("whsec_")
    try:
        key_bytes = base64.b64decode(raw_secret)
    except Exception:
        key_bytes = secret.encode("utf-8")

    signed_content = f"{msg_id}.{timestamp}.".encode() + raw_body
    sig = base64.b64encode(hmac.new(key_bytes, signed_content, hashlib.sha256).digest()).decode(
        "utf-8"
    )
    return {
        "webhook-id": msg_id,
        "webhook-timestamp": timestamp,
        "webhook-signature": f"v1,{sig}",
    }


class RecallClientBase(ABC):
    """Abstract interface for Recall.ai meeting bot operations."""

    @abstractmethod
    async def create_bot(
        self,
        meeting_url: str,
        bot_name: str = "Vinxa Notetaker",
        join_at: str | None = None,
        recording_config: dict[str, Any] | None = None,
        language: str = "auto",
    ) -> str:
        """Create a bot to join a meeting and return its bot_id."""

    @abstractmethod
    async def get_bot(self, bot_id: str) -> RecallBotResponse:
        """Fetch bot metadata and status changes."""

    @abstractmethod
    async def list_participants(self, bot_id: str) -> list[dict[str, Any]]:
        """List participants recorded for a bot."""

    @abstractmethod
    async def get_transcript(self, bot_id: str) -> list[dict[str, Any]]:
        """Fetch normalized transcript segments for a bot."""

    @abstractmethod
    async def get_recording_urls(self, bot_id: str) -> RecallRecordingUrls:
        """Extract media shortcut download URLs for a bot."""

    @abstractmethod
    async def leave_call(self, bot_id: str) -> None:
        """Instruct the bot to leave the active meeting."""

    @abstractmethod
    async def delete_bot(self, bot_id: str) -> None:
        """Delete a scheduled or completed bot."""

    @abstractmethod
    async def send_chat_message(self, bot_id: str, message: str) -> None:
        """Send a chat message into the active meeting as the bot."""


class RecallClient(RecallClientBase):
    """Production HTTP client for the Recall.ai v1 API."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout_sec: float = 15.0,
        max_retries: int = 3,
    ) -> None:
        settings = get_settings()
        self.api_key = api_key if api_key is not None else settings.RECALL_API_KEY
        self.base_url = (base_url or settings.RECALL_BASE_URL).rstrip("/")
        self.public_base_url = settings.PUBLIC_BASE_URL.rstrip("/")
        self.stt_provider = settings.STT_PROVIDER
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Token {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _default_recording_config(self, language: str = "auto") -> dict[str, Any]:
        from app.services.multilingual import map_meeting_language_to_deepgram

        dg_lang = map_meeting_language_to_deepgram(language)
        if self.stt_provider == "assemblyai":
            transcript_provider: dict[str, Any] = {"assembly_ai_v3_streaming": {}}
        else:
            transcript_provider = {
                "deepgram_streaming": {
                    "model": "nova-3",
                    "language": dg_lang,
                    "diarize": True,
                }
            }

        return {
            "transcript": {
                "provider": transcript_provider,
                "diarization": {"use_separate_streams_when_available": True},
            },
            "participant_events": {},
            "video_mixed_mp4": {},
            "audio_mixed_mp3": {},
            "chat": {
                "on_bot_join": {
                    "send_to": "everyone",
                    "message": (
                        "Vinxa is recording this meeting for notes. "
                        "By remaining in the call, participants consent to transcription."
                    ),
                }
            },
            "realtime_endpoints": [
                {
                    "type": "webhook",
                    "url": f"{self.public_base_url}/api/webhooks/recall",
                    "events": [
                        "transcript.data",
                        "transcript.partial_data",
                        "participant_events.join",
                        "participant_events.leave",
                        "participant_events.speech_on",
                        "participant_events.speech_off",
                        "participant_events.chat_message",
                    ],
                }
            ],
        }

    async def _request(
        self,
        method: str,
        path: str,
        json_body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        url = f"{self.base_url}{path}"
        last_exc: Exception | None = None
        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            for attempt in range(self.max_retries + 1):
                try:
                    resp = await client.request(
                        method=method,
                        url=url,
                        headers=self._headers(),
                        json=json_body,
                    )
                    if resp.status_code in _RETRYABLE_STATUS_CODES and attempt < self.max_retries:
                        backoff = 0.5 * (2**attempt)
                        logger.warning(
                            "Recall API %s %s returned %d, retrying in %.1fs",
                            method,
                            path,
                            resp.status_code,
                            backoff,
                        )
                        await asyncio.sleep(backoff)
                        continue
                    resp.raise_for_status()
                    return resp
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = exc
                    if attempt < self.max_retries:
                        backoff = 0.5 * (2**attempt)
                        await asyncio.sleep(backoff)
                        continue
                    raise
        assert last_exc is not None
        raise last_exc

    async def create_bot(
        self,
        meeting_url: str,
        bot_name: str = "Vinxa Notetaker",
        join_at: str | None = None,
        recording_config: dict[str, Any] | None = None,
        language: str = "auto",
    ) -> str:
        """Create a Recall bot with deepgram/assemblyai streaming & separate-stream diarization."""
        payload: dict[str, Any] = {
            "meeting_url": meeting_url,
            "bot_name": bot_name,
            "recording_config": recording_config
            or self._default_recording_config(language=language),
        }
        if join_at is not None:
            payload["join_at"] = join_at

        resp = await self._request("POST", "/bot/", json_body=payload)
        data = resp.json()
        return str(data["id"])

    async def get_bot(self, bot_id: str) -> RecallBotResponse:
        """Fetch bot metadata, status changes, and recordings."""
        resp = await self._request("GET", f"/bot/{bot_id}/")
        return RecallBotResponse.model_validate(resp.json())

    async def list_participants(self, bot_id: str) -> list[dict[str, Any]]:
        """Download participant list from bot recording media_shortcuts if available."""
        urls = await self.get_recording_urls(bot_id)
        if not urls.participant_events_url:
            return []
        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            resp = await client.get(urls.participant_events_url)
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else []

    async def get_transcript(self, bot_id: str) -> list[dict[str, Any]]:
        """Download transcript JSON from bot recording media_shortcuts."""
        urls = await self.get_recording_urls(bot_id)
        if not urls.transcript_url:
            return []
        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            resp = await client.get(urls.transcript_url)
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else []

    async def get_recording_urls(self, bot_id: str) -> RecallRecordingUrls:
        """Extract media_shortcuts URLs from the latest bot recording."""
        bot = await self.get_bot(bot_id)
        if not bot.recordings:
            return RecallRecordingUrls()
        shortcuts = bot.recordings[-1].get("media_shortcuts", {})
        return RecallRecordingUrls(
            transcript_url=shortcuts.get("transcript", {}).get("data", {}).get("download_url"),
            participant_events_url=shortcuts.get("participant_events", {})
            .get("data", {})
            .get("participants_download_url"),
            speaker_timeline_url=shortcuts.get("participant_events", {})
            .get("data", {})
            .get("speaker_timeline_download_url"),
            audio_url=shortcuts.get("audio_mixed", {}).get("data", {}).get("download_url"),
            video_url=shortcuts.get("video_mixed", {}).get("data", {}).get("download_url"),
        )

    async def leave_call(self, bot_id: str) -> None:
        """Disconnect the bot from the active meeting."""
        await self._request("POST", f"/bot/{bot_id}/leave_call/")

    async def delete_bot(self, bot_id: str) -> None:
        """Delete a bot resource."""
        await self._request("DELETE", f"/bot/{bot_id}/")

    async def send_chat_message(self, bot_id: str, message: str) -> None:
        """Send a chat message into the active meeting via Recall.ai."""
        await self._request(
            "POST",
            f"/bot/{bot_id}/send_chat_message/",
            json_body={"message": message[:1000]},
        )


class MockRecallClient(RecallClientBase):
    """Mock Recall client that replays sample webhook streams to our webhook endpoint."""

    def __init__(self, sample_dir: Path | None = None) -> None:
        default_dir = Path(__file__).resolve().parents[3] / "sample_data"
        if not default_dir.exists() and Path("/sample_data").exists():
            default_dir = Path("/sample_data")
        self.sample_dir = sample_dir or default_dir
        self._bots: dict[str, dict[str, Any]] = {}
        self.sent_chat_messages: list[tuple[str, str]] = []

    async def create_bot(
        self,
        meeting_url: str,
        bot_name: str = "Vinxa Notetaker",
        join_at: str | None = None,
        recording_config: dict[str, Any] | None = None,
        language: str = "auto",
    ) -> str:
        """Create a mock bot ID and schedule background webhook replay."""
        bot_id = f"mock-bot-{uuid.uuid4().hex[:12]}"
        self._bots[bot_id] = {
            "id": bot_id,
            "meeting_url": meeting_url,
            "bot_name": bot_name,
            "join_at": join_at,
        }
        sample_name = (
            "mock_meeting_overlap.json"
            if "overlap" in meeting_url.lower()
            else "mock_meeting_clean.json"
        )
        asyncio.create_task(self.replay_sample_events(bot_id, sample_name))
        return bot_id

    async def replay_sample_events(
        self,
        bot_id: str,
        sample_filename: str = "mock_meeting_clean.json",
        delay_sec: float = 0.05,
        base_url: str | None = None,
    ) -> None:
        """Replay a prepared JSON event stream to /api/webhooks/recall."""
        sample_path = self.sample_dir / sample_filename
        if not sample_path.exists():
            logger.warning("Mock sample file not found: %s", sample_path)
            return

        events = json.loads(sample_path.read_text(encoding="utf-8"))
        settings = get_settings()
        target_base = (base_url or settings.PUBLIC_BASE_URL).rstrip("/")
        webhook_url = f"{target_base}/api/webhooks/recall"
        secret = settings.RECALL_WEBHOOK_SECRET or "whsec_bW9ja19zZWNyZXRfZm9yX3Zpbnhh"

        async with httpx.AsyncClient(timeout=10.0) as client:
            for item in events:
                payload = json.loads(json.dumps(item).replace("__BOT_ID__", bot_id))
                raw_body = json.dumps(payload).encode("utf-8")
                msg_id = f"msg_{uuid.uuid4().hex}"
                sig_headers = build_recall_signature_headers(raw_body, secret, msg_id)
                try:
                    await client.post(
                        webhook_url,
                        content=raw_body,
                        headers={"Content-Type": "application/json", **sig_headers},
                    )
                except Exception as exc:
                    logger.warning("Mock webhook replay POST failed: %s", exc)
                await asyncio.sleep(delay_sec)

    async def get_bot(self, bot_id: str) -> RecallBotResponse:
        info = self._bots.get(bot_id, {"id": bot_id})
        return RecallBotResponse(id=bot_id, meeting_url=info.get("meeting_url"))

    async def list_participants(self, bot_id: str) -> list[dict[str, Any]]:
        return [
            {"id": "p-1", "name": "Anchal Keshri", "is_host": True},
            {"id": "p-2", "name": "Rohan Verma", "is_host": False},
            {"id": "p-3", "name": "Priya Nair", "is_host": False},
        ]

    async def get_transcript(self, bot_id: str) -> list[dict[str, Any]]:
        return []

    async def get_recording_urls(self, bot_id: str) -> RecallRecordingUrls:
        return RecallRecordingUrls()

    async def leave_call(self, bot_id: str) -> None:
        logger.info("MockRecallClient leave_call bot_id=%s", bot_id)

    async def delete_bot(self, bot_id: str) -> None:
        self._bots.pop(bot_id, None)

    async def send_chat_message(self, bot_id: str, message: str) -> None:
        self.sent_chat_messages.append((bot_id, message))
        logger.info("MockRecallClient chat reply bot_id=%s len=%d", bot_id, len(message))


def get_recall_client() -> RecallClientBase:
    """Return MockRecallClient when MOCK_MODE=true, else production RecallClient."""
    if get_settings().MOCK_MODE:
        return MockRecallClient()
    return RecallClient()
