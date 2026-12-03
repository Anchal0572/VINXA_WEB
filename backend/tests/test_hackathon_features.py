from __future__ import annotations

import os
import uuid

import pytest
from fastapi.testclient import TestClient

from app.db.session import SessionLocal
from app.main import app


def _db_available() -> bool:
    if os.getenv("SKIP_DB_TESTS") == "1":
        return False
    try:
        from sqlalchemy import text

        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _db_available(), reason="PostgreSQL is not reachable.")
def test_browser_session_ws_highlights_share_and_webhook() -> None:
    """Verify browser recording WS, highlights list, rich share payload, and Jira/ADO webhook."""
    client = TestClient(app)

    # 1. Start browser recording session
    sess_resp = client.post(
        "/api/meetings/browser-session",
        json={"title": "Browser Mic+Tab Test", "language": "auto", "speaker_name": "Anchal"},
    )
    assert sess_resp.status_code == 201
    meeting_id = sess_resp.json()["id"]

    # 2. Stream audio chunks over WebSocket and stop
    with client.websocket_connect(f"/ws/meetings/{meeting_id}/audio?speaker=Anchal") as ws:
        ws.send_bytes(b"\x1a\x45\xdf\xa3mock-webm-audio")
        msg = ws.receive_json()
        assert msg["type"] == "transcript"
        assert msg["speaker_name"] == "Anchal"
        ws.send_json({"type": "stop"})
        done = ws.receive_json()
        assert done["type"] == "completed"

    # 3. Highlight a moment and list highlights
    tr = client.get(f"/api/meetings/{meeting_id}/transcript").json()
    assert len(tr["items"]) >= 1
    first_seg = tr["items"][0]
    sb_resp = client.post(
        f"/api/meetings/{meeting_id}/soundbites",
        json={
            "start_ms": first_seg["start_ms"],
            "end_ms": first_seg["end_ms"],
            "title": "Key Moment",
        },
    )
    assert sb_resp.status_code == 201
    sb_list = client.get(f"/api/meetings/{meeting_id}/soundbites")
    assert sb_list.status_code == 200
    assert len(sb_list.json()) == 1

    # 4. Shareable read-only link
    share_resp = client.post(f"/api/meetings/{meeting_id}/share")
    assert share_resp.status_code == 201
    token = share_resp.json()["share_token"]
    pub = client.post(f"/api/share/{token}")
    assert pub.status_code == 200
    assert pub.json()["meeting"]["title"] == "Browser Mic+Tab Test"
    assert len(pub.json()["segments"]) >= 1

    # 5. Jira / Azure DevOps action-item webhook + SSRF rejection
    bad_wh = client.post(
        "/api/action-items/webhook",
        json={"webhook_url": "http://127.0.0.1:9000/hook", "target": "jira"},
    )
    assert bad_wh.status_code == 400

    ok_wh = client.post(
        "/api/action-items/webhook",
        json={
            "webhook_url": "https://hooks.example.com/jira",
            "target": "jira",
            "meeting_id": str(uuid.UUID(meeting_id)),
        },
    )
    assert ok_wh.status_code == 200
    assert ok_wh.json()["target"] == "jira"
