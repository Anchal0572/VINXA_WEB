from __future__ import annotations

import json
import logging
import time
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.clients.llm import MockLLMClient
from app.core.config import get_settings
from app.core.logging import JsonFormatter, meeting_id_ctx, redact_secrets, request_id_ctx
from app.core.rate_limit import check_rate_limit, reset_memory_rate_limiter
from app.core.security import hash_password, verify_password
from app.db.session import SessionLocal, check_db_connection
from app.main import app
from app.models.communication import JobRun
from app.models.enums import MeetingPlatform, MeetingStatus, SpeakerSource
from app.models.intelligence import ActionItem, Chunk, Summary
from app.schemas.meeting import MeetingCreate, TranscriptSegmentCreate
from app.schemas.user import UserCreate
from app.services.crud import (
    create_meeting,
    create_transcript_segment,
    create_user,
    delete_meeting,
)
from app.services.rag.indexer import build_speaker_turn_chunks, index_meeting
from app.services.rag.retriever import parse_date_filters, parse_query_understanding
from app.services.recall_events import (
    process_recall_event_payload,
    recover_partial_transcript_from_recall,
)
from app.utils.meeting_url import detect_platform_and_validate_url


def _db_available() -> bool:
    try:
        return check_db_connection()
    except SQLAlchemyError:
        return False


def test_argon2_password_hashing_and_legacy_fallback() -> None:
    hashed = hash_password("S3cur3P@ssword!")
    assert hashed.startswith("$argon2")
    assert verify_password("S3cur3P@ssword!", hashed) is True
    assert verify_password("wrong", hashed) is False
    assert verify_password("anything", "invalid_format") is False


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://meet.google.com/abc-defg-hij",
        "https://169.254.169.254/latest/meta-data",
        "https://127.0.0.1/meet",
        "https://localhost:8000/meeting",
        "https://user:pass@meet.google.com/abc-defg-hij",
        "https://meet.google.com:8443/abc-defg-hij",
        "https://evil.example.com/room",
        "ftp://zoom.us/j/123456",
    ],
)
def test_ssrf_blocks_disallowed_meeting_urls(bad_url: str) -> None:
    with pytest.raises(ValueError):
        detect_platform_and_validate_url(bad_url)


def test_secret_redaction_and_json_logs_include_request_and_meeting_id() -> None:
    raw = (
        "Failed calling ?key=AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz "
        "with whsec_abc123== and Bearer tok_xyz_999 and re_1234567890"
    )
    cleaned = redact_secrets(raw)
    assert "AIzaSy" not in cleaned
    assert "whsec_abc123" not in cleaned
    assert "tok_xyz_999" not in cleaned
    assert "re_1234567890" not in cleaned

    req_tok = request_id_ctx.set("req-test-1")
    mtg_tok = meeting_id_ctx.set("mtg-test-2")
    try:
        record = logging.LogRecord(
            name="vinxa.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Webhook secret whsec_secret123 processed",
            args=(),
            exc_info=None,
        )
        formatted = json.loads(JsonFormatter().format(record))
        assert formatted["request_id"] == "req-test-1"
        assert formatted["meeting_id"] == "mtg-test-2"
        assert "whsec_secret123" not in formatted["message"]
    finally:
        meeting_id_ctx.reset(mtg_tok)
        request_id_ctx.reset(req_tok)


@pytest.mark.asyncio
async def test_rate_limiter_enforces_limit_with_memory_fallback() -> None:
    reset_memory_rate_limiter()
    with patch("app.core.rate_limit.aioredis.Redis.from_url", side_effect=RuntimeError("no redis")):
        ok1, _ = await check_rate_limit("test:ip:1.2.3.4", limit=2, window_sec=60)
        ok2, _ = await check_rate_limit("test:ip:1.2.3.4", limit=2, window_sec=60)
        ok3, retry_after = await check_rate_limit("test:ip:1.2.3.4", limit=2, window_sec=60)
    assert ok1 is True
    assert ok2 is True
    assert ok3 is False
    assert retry_after >= 1


def test_prometheus_metrics_endpoint() -> None:
    client = TestClient(app)
    res = client.get("/metrics")
    assert res.status_code == 200
    assert "vinxa_http_requests_total" in res.text


def test_auth_csrf_isolation_dlq_and_pagination() -> None:
    if not _db_available():
        pytest.skip("PostgreSQL not available")

    client_a = TestClient(app)
    client_b = TestClient(app)

    email_a = f"user_a_{uuid.uuid4().hex[:8]}@vinxa.ai"
    email_b = f"user_b_{uuid.uuid4().hex[:8]}@vinxa.ai"

    # Signup sets httpOnly vinxa_token + vinxa_csrf
    r_a = client_a.post(
        "/api/auth/signup",
        json={"email": email_a, "password": "Password123!", "name": "User A"},
    )
    assert r_a.status_code == 201
    csrf_a = client_a.cookies.get("vinxa_csrf")
    assert csrf_a

    r_b = client_b.post(
        "/api/auth/signup",
        json={"email": email_b, "password": "Password123!", "name": "User B"},
    )
    assert r_b.status_code == 201
    csrf_b = client_b.cookies.get("vinxa_csrf")
    assert csrf_b

    # CSRF check: missing X-CSRF-Token header when vinxa_token cookie is sent -> 403
    r_no_csrf = client_a.post(
        "/api/meetings",
        json={"meeting_url": "https://meet.google.com/abc-defg-hij", "title": "Blocked"},
    )
    assert r_no_csrf.status_code == 403

    # Create meeting as User A with valid CSRF token
    r_create = client_a.post(
        "/api/meetings",
        headers={"X-CSRF-Token": csrf_a},
        json={
            "meeting_url": "https://meet.google.com/abc-defg-hij",
            "title": "User A Private Sync",
        },
    )
    assert r_create.status_code == 201
    meeting_id = uuid.UUID(r_create.json()["id"])

    # Seed segment, summary, action item, and chunk on User A's meeting
    with SessionLocal() as db:
        from app.models.meeting import Meeting

        meeting = db.get(Meeting, meeting_id)
        assert meeting is not None
        seg = create_transcript_segment(
            db,
            TranscriptSegmentCreate(
                meeting_id=meeting.id,
                speaker_name="User A",
                speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                start_ms=0,
                end_ms=2000,
                text="Secret roadmap launch code alpha-99.",
                is_final=True,
            ),
        )
        db.add(Summary(meeting_id=meeting.id, tldr="Secret A summary"))
        db.add(
            ActionItem(
                meeting_id=meeting.id,
                owner_name="User A",
                description="Ship secret alpha-99",
            )
        )
        db.add(
            Chunk(
                meeting_id=meeting.id,
                segment_ids=[seg.id],
                speaker_names=["User A"],
                start_ms=0,
                end_ms=2000,
                text="Secret roadmap launch code alpha-99.",
                embedding=[0.01] * get_settings().EMBEDDING_DIM,
            )
        )
        dlq_job = JobRun(
            job_name="process_recall_webhook_event",
            idempotency_key=f"test_dlq_{uuid.uuid4().hex[:8]}",
            meeting_id=meeting.id,
            payload={"event_id": "evt-dlq-1", "payload": {"event": "bot.done"}},
            status="dead_letter",
            attempts=3,
            max_attempts=3,
            last_error="Simulated timeout",
        )
        db.add(dlq_job)
        db.commit()
        dlq_id = dlq_job.id

    try:
        # Per-user isolation: User B cannot see or access User A's meeting, transcript, summary, action items, search, or chats
        assert client_b.get(f"/api/meetings/{meeting_id}").status_code == 404
        assert client_b.get(f"/api/meetings/{meeting_id}/transcript").status_code == 404
        assert client_b.get(f"/api/meetings/{meeting_id}/summary").status_code == 404
        assert client_b.get(f"/api/meetings/{meeting_id}/emails").status_code == 404
        assert client_b.get(f"/api/meetings/{meeting_id}/health-score").status_code == 404
        assert (
            client_b.delete(
                f"/api/meetings/{meeting_id}", headers={"X-CSRF-Token": csrf_b}
            ).status_code
            == 404
        )
        assert all(
            m["id"] != str(meeting_id)
            for m in client_b.get("/api/meetings?limit=10&offset=0").json()
        )
        assert all(
            ai["meeting_id"] != str(meeting_id)
            for ai in client_b.get("/api/action-items?limit=10&offset=0").json()
        )
        search_b = client_b.post("/api/search?q=alpha-99", headers={"X-CSRF-Token": csrf_b})
        assert search_b.status_code == 200
        assert search_b.json()["total"] == 0

        # Chat session isolation
        chat_a = client_a.post(
            "/api/chat/sessions",
            headers={"X-CSRF-Token": csrf_a},
            json={"title": "A Chat", "scope": "meeting", "meeting_ids": [str(meeting_id)]},
        )
        assert chat_a.status_code == 201
        sess_a_id = chat_a.json()["id"]
        assert client_b.get(f"/api/chat/sessions/{sess_a_id}").status_code == 404
        assert (
            client_b.post(
                "/api/chat/sessions",
                headers={"X-CSRF-Token": csrf_b},
                json={"title": "Steal A", "scope": "meeting", "meeting_ids": [str(meeting_id)]},
            ).status_code
            == 404
        )

        # DLQ list & retry button API
        jobs_res = client_a.get("/api/admin/jobs?status=dead_letter&limit=10&offset=0")
        assert jobs_res.status_code == 200
        assert any(j["id"] == str(dlq_id) for j in jobs_res.json()["items"])

        retry_res = client_a.post(
            f"/api/admin/jobs/{dlq_id}/retry",
            headers={"X-CSRF-Token": csrf_a},
        )
        assert retry_res.status_code == 200
        assert retry_res.json()["status"] == "queued"

        # REQUIRE_AUTH=true rejects unauthenticated calls
        anon_client = TestClient(app)
        with patch.dict("os.environ", {"REQUIRE_AUTH": "true"}):
            get_settings.cache_clear()
            assert anon_client.get("/api/meetings").status_code == 401
        get_settings.cache_clear()
    finally:
        with SessionLocal() as db:
            from app.models.meeting import Meeting

            m = db.get(Meeting, meeting_id)
            if m is not None:
                delete_meeting(db, m)
            j = db.get(JobRun, dlq_id)
            if j is not None:
                db.delete(j)
                db.commit()


@pytest.mark.asyncio
async def test_kicked_bot_and_partial_transcript_recovery() -> None:
    if not _db_available():
        pytest.skip("PostgreSQL not available")

    with SessionLocal() as db:
        user = create_user(
            db,
            UserCreate(
                email=f"rec_{uuid.uuid4().hex[:8]}@vinxa.ai",
                password_hash=hash_password("Pass1234!"),
                name="Recovery Tester",
            ),
        )
        meeting = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="Bot Kicked & Recovery Test",
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/abc-defg-hij",
                recall_bot_id=f"bot_rec_{uuid.uuid4().hex[:8]}",
                status=MeetingStatus.JOINING,
            ),
        )
        try:
            # 1. Partial transcript recovery
            fake_recall = AsyncMock()
            fake_recall.get_transcript = AsyncMock(
                return_value=[
                    {
                        "speaker_name": "Anchal",
                        "start_ms": 1000,
                        "end_ms": 4000,
                        "text": "Recovered utterance from Recall API.",
                    }
                ]
            )
            recovered = await recover_partial_transcript_from_recall(db, meeting, fake_recall)
            assert recovered == 1

            # 2. Bot kicked / never admitted transitions gracefully to FAILED
            process_recall_event_payload(
                db,
                event_id=f"evt_kick_{uuid.uuid4().hex[:6]}",
                payload={
                    "event": "bot.fatal",
                    "data": {
                        "bot": {"id": meeting.recall_bot_id},
                        "data": {"code": "fatal", "sub_code": "bot_kicked"},
                    },
                },
            )
            db.refresh(meeting)
            assert meeting.status == MeetingStatus.FAILED
            assert (meeting.meeting_stats or {}).get("termination_reason") == "bot_kicked"
        finally:
            delete_meeting(db, meeting)


@pytest.mark.asyncio
async def test_two_hour_meeting_20k_words_processing_performance() -> None:
    if not _db_available():
        pytest.skip("PostgreSQL not available")

    with SessionLocal() as db:
        user = create_user(
            db,
            UserCreate(
                email=f"perf_{uuid.uuid4().hex[:8]}@vinxa.ai",
                password_hash=hash_password("Pass1234!"),
                name="Perf User",
            ),
        )
        meeting = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="2-Hour All Hands Benchmark",
                platform=MeetingPlatform.ZOOM,
                meeting_url="https://zoom.us/j/123456789",
                status=MeetingStatus.COMPLETED,
            ),
        )
        try:
            # Build ~20,000 words across 400 segments (50 words each)
            sample_50_words = " ".join(["architecture"] * 25 + ["deployment"] * 25)
            for idx in range(400):
                create_transcript_segment(
                    db,
                    TranscriptSegmentCreate(
                        meeting_id=meeting.id,
                        speaker_name="Alice" if idx % 2 == 0 else "Bob",
                        speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                        start_ms=idx * 18000,
                        end_ms=idx * 18000 + 15000,
                        text=f"Segment {idx}: {sample_50_words}",
                        is_final=True,
                    ),
                )

            t0 = time.monotonic()
            chunk_count = await index_meeting(db, meeting, llm_client=MockLLMClient())
            elapsed = time.monotonic() - t0
            assert chunk_count >= 20
            assert elapsed < 10.0
        finally:
            delete_meeting(db, meeting)


@pytest.mark.asyncio
async def test_rag_query_understanding_and_chunking_edge_cases() -> None:
    d_from, d_to = parse_date_filters("What happened yesterday?")
    assert d_from is not None and d_to is not None
    d_from2, d_to2 = parse_date_filters("What happened today?")
    assert d_from2 is not None and d_to2 is not None
    d_from3, d_to3 = parse_date_filters("Summarize last week")
    assert d_from3 is not None and d_to3 is not None

    qu = await parse_query_understanding(
        "What did Anchal say on Google Meet?",
        history=[{"role": "user", "content": "Tell me about Q4"}],
        llm_client=MockLLMClient(),
        known_speakers=["Anchal Keshri"],
    )
    assert qu.speaker_name == "Anchal Keshri"
    assert qu.platform == MeetingPlatform.MEET

    # Empty turns -> empty chunks
    from datetime import UTC, datetime

    from app.models.meeting import Meeting

    dummy_meeting = Meeting(
        id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        title="Empty",
        platform=MeetingPlatform.MEET,
        meeting_url="https://meet.google.com/abc-defg-hij",
        created_at=datetime.now(UTC),
    )
    assert build_speaker_turn_chunks(dummy_meeting, []) == []
