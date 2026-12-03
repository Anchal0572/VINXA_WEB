from __future__ import annotations

import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.clients.llm import MockLLMClient
from app.clients.recall import MockRecallClient
from app.core.security import create_access_token, hash_password
from app.db.session import SessionLocal, check_db_connection
from app.main import app
from app.models.enums import MeetingPlatform, MeetingStatus, SpeakerSource
from app.schemas.meeting import MeetingCreate, ParticipantCreate, TranscriptSegmentCreate
from app.schemas.user import UserCreate
from app.services.crud import (
    create_meeting,
    create_participant,
    create_transcript_segment,
    create_user,
    delete_meeting,
)
from app.services.live_assist import (
    answer_live_question,
    clear_live_assist_caches,
    generate_live_catchup,
)


def _db_available() -> bool:
    try:
        return check_db_connection()
    except SQLAlchemyError:
        return False


@pytest.mark.asyncio
async def test_live_catchup_incremental_cache_and_live_ask() -> None:
    if not _db_available():
        pytest.skip("PostgreSQL is not reachable.")

    clear_live_assist_caches()
    client = TestClient(app)
    other_client = TestClient(app)
    mock_llm = MockLLMClient()
    suffix = uuid.uuid4().hex[:8]

    with SessionLocal() as db:
        user = create_user(
            db,
            UserCreate(
                email=f"live_{suffix}@vinxa.ai",
                password_hash=hash_password("Password123!"),
                name="Anchal Keshri",
            ),
        )
        other_user = create_user(
            db,
            UserCreate(
                email=f"live_other_{suffix}@vinxa.ai",
                password_hash=hash_password("Password123!"),
                name="Other User",
            ),
        )
        client.headers.update(
            {"Authorization": f"Bearer {create_access_token(user.id, user.email)}"}
        )
        other_client.headers.update(
            {"Authorization": f"Bearer {create_access_token(other_user.id, other_user.email)}"}
        )

        meeting = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="Live Q4 Budget Sync",
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/liv-e123-456",
                recall_bot_id=f"bot_live_{suffix}",
                status=MeetingStatus.IN_CALL,
            ),
        )
        p1 = create_participant(
            db,
            ParticipantCreate(meeting_id=meeting.id, display_name="Anchal Keshri", is_host=True),
        )
        p2 = create_participant(
            db,
            ParticipantCreate(meeting_id=meeting.id, display_name="Rohan Verma", is_host=False),
        )

        try:
            # First 3 minutes: 0..180_000 ms
            create_transcript_segment(
                db,
                TranscriptSegmentCreate(
                    meeting_id=meeting.id,
                    participant_id=p2.id,
                    speaker_name="Rohan Verma",
                    speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                    start_ms=30_000,
                    end_ms=45_000,
                    text="We agreed on a 50k budget for the Q4 launch and Anchal will review.",
                    is_final=True,
                ),
            )
            create_transcript_segment(
                db,
                TranscriptSegmentCreate(
                    meeting_id=meeting.id,
                    participant_id=p1.id,
                    speaker_name="Anchal Keshri",
                    speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                    start_ms=120_000,
                    end_ms=135_000,
                    text="Should we also include marketing spend in this budget?",
                    is_final=False,  # partial segment
                ),
            )
            # Segment at minute 4 (> 3 minutes) should be excluded when minutes=3
            create_transcript_segment(
                db,
                TranscriptSegmentCreate(
                    meeting_id=meeting.id,
                    participant_id=p2.id,
                    speaker_name="Rohan Verma",
                    speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                    start_ms=210_000,
                    end_ms=220_000,
                    text="Minute four secret topic about hiring.",
                    is_final=True,
                ),
            )

            # 1. Catchup for first 3 minutes
            cu3 = await generate_live_catchup(
                db, meeting, requesting_user=user, minutes=3, llm_client=mock_llm
            )
            assert cu3.cache_hit is False
            assert cu3.has_partial_segments is True
            joined3 = " ".join(cu3.bullets)
            assert "50k budget" in joined3
            assert "(in progress)" in joined3
            assert "Minute four secret topic" not in joined3
            assert len(cu3.decisions_so_far) >= 1
            assert len(cu3.open_questions) >= 1
            assert len(cu3.mentions_of_user) >= 1

            # 2. Immediate repeat -> cache hit (<= 30s delta)
            cu3_cached = await generate_live_catchup(
                db, meeting, requesting_user=user, minutes=3, llm_client=mock_llm
            )
            assert cu3_cached.cache_hit is True

            # 3. Full catchup + >30s new transcript -> incremental update
            cu_all_1 = await generate_live_catchup(
                db, meeting, requesting_user=user, minutes=None, llm_client=mock_llm
            )
            assert cu_all_1.cache_hit is False

            create_transcript_segment(
                db,
                TranscriptSegmentCreate(
                    meeting_id=meeting.id,
                    participant_id=p2.id,
                    speaker_name="Rohan Verma",
                    speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                    start_ms=270_000,
                    end_ms=285_000,
                    text="We finalized the deployment checklist for Friday.",
                    is_final=True,
                ),
            )
            cu_all_2 = await generate_live_catchup(
                db, meeting, requesting_user=user, minutes=None, llm_client=mock_llm
            )
            assert cu_all_2.cache_hit is False
            assert any("deployment checklist" in b for b in cu_all_2.bullets)

            # 4. Ask during the meeting (< 5 seconds, with citations)
            t0 = time.monotonic()
            ask_res = await answer_live_question(
                db,
                meeting,
                "What did we decide about the budget so far?",
                llm_client=mock_llm,
            )
            elapsed = time.monotonic() - t0
            assert elapsed < 5.0
            assert len(ask_res.citations) >= 1
            assert ask_res.citations[0].meeting_id == meeting.id

            # 5. API endpoints & per-user isolation
            r_cu = client.post(f"/api/meetings/{meeting.id}/catchup?minutes=3")
            assert r_cu.status_code == 200
            assert len(r_cu.json()["bullets"]) >= 1

            r_ask = client.post(
                f"/api/meetings/{meeting.id}/live-ask",
                json={"question": "What did we decide about the budget so far?"},
            )
            assert r_ask.status_code == 200
            assert len(r_ask.json()["citations"]) >= 1

            assert other_client.post(f"/api/meetings/{meeting.id}/catchup").status_code == 404
            assert (
                other_client.post(
                    f"/api/meetings/{meeting.id}/live-ask",
                    json={"question": "budget"},
                ).status_code
                == 404
            )

            # 6. MockRecallClient chat send
            mock_recall = MockRecallClient()
            await mock_recall.send_chat_message(
                meeting.recall_bot_id or "", "Catch-up: 50k budget agreed."
            )
            assert len(mock_recall.sent_chat_messages) == 1
        finally:
            delete_meeting(db, meeting)
