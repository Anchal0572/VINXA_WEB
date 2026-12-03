from __future__ import annotations

import json
import time
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.clients.recall import (
    RecallClient,
    build_recall_signature_headers,
    verify_recall_webhook_signature,
)
from app.db.session import get_db
from app.main import app
from app.models.enums import MeetingPlatform
from app.utils.meeting_url import detect_platform_and_validate_url

client = TestClient(app)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://meet.google.com/abc-defg-hij", MeetingPlatform.MEET),
        ("https://us02web.zoom.us/j/123456789", MeetingPlatform.ZOOM),
        ("https://zoom.us/j/987654321", MeetingPlatform.ZOOM),
        ("https://teams.microsoft.com/l/meetup-join/123", MeetingPlatform.TEAMS),
        ("https://teams.live.com/meet/123", MeetingPlatform.TEAMS),
        ("https://whereby.com/team-room", MeetingPlatform.OTHER),
    ],
)
def test_detect_platform_and_validate_url(url: str, expected: MeetingPlatform) -> None:
    """Platform detection accurately classifies Meet, Zoom, Teams, and Other URLs."""
    assert detect_platform_and_validate_url(url) == expected


@pytest.mark.parametrize("bad_url", ["not-a-url", "ftp://zoom.us/j/123", "https://"])
def test_invalid_meeting_url_raises(bad_url: str) -> None:
    """Malformed or non-http(s) URLs raise ValueError."""
    with pytest.raises(ValueError):
        detect_platform_and_validate_url(bad_url)


def test_webhook_signature_verification_valid_and_invalid() -> None:
    """Svix/Recall HMAC-SHA256 verification accepts valid signatures and rejects tampering."""
    secret = "whsec_bW9ja19zZWNyZXRfZm9yX3Zpbnhh"
    body = b'{"event":"bot.joining_call","data":{"bot":{"id":"bot-1"}}}'
    headers = build_recall_signature_headers(body, secret, "msg_123")

    assert verify_recall_webhook_signature(body, headers, secret) is True

    # Tampered body fails
    assert verify_recall_webhook_signature(b'{"tampered":true}', headers, secret) is False

    # Legacy svix-* headers also verify
    svix_headers = {
        "svix-id": headers["webhook-id"],
        "svix-timestamp": headers["webhook-timestamp"],
        "svix-signature": headers["webhook-signature"],
    }
    assert verify_recall_webhook_signature(body, svix_headers, secret) is True

    # Expired timestamp fails
    expired_headers = dict(headers)
    expired_headers["webhook-timestamp"] = str(int(time.time()) - 1000)
    assert verify_recall_webhook_signature(body, expired_headers, secret) is False


def test_recall_webhook_endpoint_idempotency() -> None:
    """POST /api/webhooks/recall verifies signature, dedupes event_id, and enqueues once."""
    secret = "whsec_bW9ja19zZWNyZXRfZm9yX3Zpbnhh"
    payload = {"event": "bot.joining_call", "data": {"bot": {"id": "bot-xyz"}}}
    raw_body = json.dumps(payload).encode("utf-8")
    headers = build_recall_signature_headers(raw_body, secret, "msg_dedupe_1")

    fake_db = MagicMock()
    app.dependency_overrides[get_db] = lambda: fake_db
    try:
        with (
            patch("app.api.webhooks.enqueue_recall_event", new=AsyncMock()) as mock_enqueue,
            patch(
                "app.api.webhooks.record_webhook_event_if_new",
                side_effect=[(MagicMock(), True), (MagicMock(), False)],
            ),
        ):
            r1 = client.post(
                "/api/webhooks/recall",
                content=raw_body,
                headers={"Content-Type": "application/json", **headers},
            )
            r2 = client.post(
                "/api/webhooks/recall",
                content=raw_body,
                headers={"Content-Type": "application/json", **headers},
            )

        assert r1.status_code == 200
        assert r1.json()["duplicate"] is False
        assert r2.status_code == 200
        assert r2.json()["duplicate"] is True
        mock_enqueue.assert_awaited_once()
    finally:
        app.dependency_overrides.clear()


def test_recall_webhook_rejects_bad_signature() -> None:
    """POST /api/webhooks/recall returns 401 on invalid signature."""
    fake_db = MagicMock()
    app.dependency_overrides[get_db] = lambda: fake_db
    try:
        resp = client.post(
            "/api/webhooks/recall",
            json={"event": "bot.done"},
            headers={
                "webhook-id": "msg_bad",
                "webhook-timestamp": str(int(time.time())),
                "webhook-signature": "v1,invalid",
            },
        )
        assert resp.status_code == 401
    finally:
        app.dependency_overrides.clear()


async def test_recall_client_create_bot_retries_on_429() -> None:
    """RecallClient retries on 429 and returns bot ID on subsequent 201."""
    bot_uuid = str(uuid.uuid4())
    req = httpx.Request("POST", "https://us-west-2.recall.ai/api/v1/bot/")
    resp_429 = httpx.Response(429, request=req)
    resp_201 = httpx.Response(201, json={"id": bot_uuid}, request=req)

    recall_client = RecallClient(api_key="test-key", max_retries=2)

    with (
        patch("httpx.AsyncClient.request", new=AsyncMock(side_effect=[resp_429, resp_201])),
        patch("asyncio.sleep", new=AsyncMock()),
    ):
        result = await recall_client.create_bot("https://meet.google.com/abc-defg-hij")

    assert result == bot_uuid
