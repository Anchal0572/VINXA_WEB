from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.clients.llm import MockLLMClient
from app.clients.mailer import MockMailerClient
from app.clients.messaging import MockMessagingClient
from app.db.session import SessionLocal, check_db_connection
from app.main import app
from app.models.enums import ActionItemStatus, MeetingPlatform, MeetingStatus, SpeakerSource
from app.models.intelligence import ActionItem, Summary
from app.schemas.meeting import MeetingCreate, ParticipantCreate, TranscriptSegmentCreate
from app.schemas.user import UserCreate
from app.services.analytics import (
    compute_cross_meeting_analytics,
    compute_meeting_health_score,
)
from app.services.crud import (
    create_meeting,
    create_participant,
    create_transcript_segment,
    create_user,
    delete_meeting,
)
from app.services.messaging_bot import (
    create_integration_link_code,
    handle_incoming_bot_message,
    push_post_meeting_digest,
)
from app.services.multilingual import build_language_instruction, detect_text_language
from app.services.prep_brief import generate_meeting_prep_brief
from app.services.rag.indexer import index_meeting
from app.services.rag.timeline import (
    answer_cross_meeting_timeline,
    is_timeline_or_comparison_question,
)
from app.services.reminders import send_due_action_item_reminders
from app.services.sharing import create_meeting_share, fetch_shared_meeting
from app.services.soundbites import create_soundbite, get_soundbite_by_token


def _db_available() -> bool:
    try:
        return check_db_connection()
    except SQLAlchemyError:
        return False


def test_multilingual_hinglish_detection() -> None:
    """Verify English, Hindi, and Hinglish code-mixed language detection."""
    assert detect_text_language("We should ship the vector index today.") == "en"
    assert (
        detect_text_language("Bhai aaj deployment karna hai aur latency check kar lo.")
        == "hi-en"
    )
    assert "Hinglish" in build_language_instruction("hi-en")


@pytest.mark.skipif(not _db_available(), reason="PostgreSQL is not reachable.")
async def test_phase9_all_differentiators_e2e(tmp_path: object) -> None:
    """Verify cross-meeting timeline, Telegram bot, reminders, analytics, soundbites, prep, share, and privacy."""
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]
    mock_llm = MockLLMClient()

    with SessionLocal() as db:
        user = create_user(
            db,
            UserCreate(
                email=f"p9-{suffix}@vinxa.ai",
                password_hash="hash",
                name="Anchal Keshri",
            ),
        )
        from app.core.security import create_access_token

        client.headers.update({"Authorization": f"Bearer {create_access_token(user.id, user.email)}"})
        m1 = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="Pricing Sync Week 1",
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/p9-w1",
                status=MeetingStatus.COMPLETED,
            ),
        )
        m2 = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="Pricing Sync Week 2",
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/p9-w2",
                status=MeetingStatus.SCHEDULED,
            ),
        )

        p1 = create_participant(
            db,
            ParticipantCreate(
                meeting_id=m1.id, display_name="Priya Nair", email="priya@vinxa.ai"
            ),
        )
        create_participant(
            db,
            ParticipantCreate(
                meeting_id=m2.id, display_name="Priya Nair", email="priya@vinxa.ai"
            ),
        )

        create_transcript_segment(
            db,
            TranscriptSegmentCreate(
                meeting_id=m1.id,
                participant_id=p1.id,
                speaker_name="Priya Nair",
                speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                speaker_confidence=0.95,
                start_ms=5000,
                end_ms=10000,
                text="Initial pricing set at $25 per seat.",
            ),
        )
        m1.meeting_stats = {
            "speakers": [
                {
                    "speaker_name": "Priya Nair",
                    "talk_time_sec": 5.0,
                    "speaking_share_pct": 100.0,
                    "interruptions_initiated": 0,
                }
            ]
        }
        db.add(
            Summary(
                meeting_id=m1.id,
                tldr="Initial pricing set at $25/seat.",
                decisions=[{"text": "Pricing $25/seat", "decided_by": "Priya Nair", "timestamp_ms": 5000}],
                detailed={"open_questions": ["Confirm enterprise tier?"]},
            )
        )
        tomorrow = datetime.now(UTC).date() + timedelta(days=1)
        ai = ActionItem(
            meeting_id=m1.id,
            owner_participant_id=p1.id,
            owner_name="Priya Nair",
            description="Send updated pricing sheet",
            due_date=tomorrow,
            priority="high",
            status=ActionItemStatus.OPEN,
        )
        db.add(ai)
        db.commit()

        await index_meeting(db, m1, llm_client=mock_llm, target_min_tokens=10, target_max_tokens=40)

        # 1. Cross-meeting timeline
        assert is_timeline_or_comparison_question("Show how pricing changed over time") is True
        tl = await answer_cross_meeting_timeline(
            db, "How did pricing change over time?", llm_client=mock_llm, meeting_ids=[m1.id]
        )
        assert "Pricing Sync Week 1" in tl.answer
        assert len(tl.citations) == 1

        # 2. Telegram bot linking + Q&A + digest
        integ = create_integration_link_code(db, user.id, provider="telegram")
        msg_client = MockMessagingClient()
        link_reply = await handle_incoming_bot_message(
            db, "telegram", "tg-chat-1", f"/start {integ.link_code}", mock_llm, msg_client
        )
        assert "Linked" in link_reply
        digest_count = await push_post_meeting_digest(db, m1, messaging_client=msg_client)
        assert digest_count == 1

        # 3. Smart reminders (1 day before due_date)
        reminded = await send_due_action_item_reminders(
            db,
            today=date.today(),
            mailer_client=MockMailerClient(),
            messaging_client=msg_client,
        )
        assert reminded == 1

        # 4. Analytics + Health score
        health = compute_meeting_health_score(db, m1)
        assert health["health_score"] > 0
        overview = compute_cross_meeting_analytics(db)
        assert overview["meetings_analyzed"] >= 2

        # 5. Soundbites
        clip = create_soundbite(db, m1, start_ms=4000, end_ms=11000, title="Pricing Clip")
        assert get_soundbite_by_token(db, clip.share_token) is not None

        # 6. Meeting prep brief
        brief = generate_meeting_prep_brief(db, m2)
        assert len(brief["open_action_items"]) >= 1
        assert len(brief["last_decisions"]) >= 1

        # 7. Shareable meeting with password
        share = create_meeting_share(db, m1, password="secret")
        with pytest.raises(PermissionError):
            fetch_shared_meeting(db, share.share_token, password="wrong")
        shared_m, _, _ = fetch_shared_meeting(db, share.share_token, password="secret")
        assert shared_m.id == m1.id

        # 9. Privacy delete endpoint
        del_resp = client.delete(f"/api/meetings/{m1.id}")
        assert del_resp.status_code == 200

        delete_meeting(db, m2)
        db.delete(user)
        db.commit()
