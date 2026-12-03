from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.clients.llm import MockLLMClient
from app.clients.mailer import MockMailerClient
from app.db.session import SessionLocal, check_db_connection
from app.main import app
from app.models.enums import ActionItemStatus, MeetingPlatform, MeetingStatus, SpeakerSource
from app.models.intelligence import ActionItem, Summary
from app.schemas.meeting import MeetingCreate, ParticipantCreate, TranscriptSegmentCreate
from app.schemas.user import UserCreate
from app.services.crud import (
    create_meeting,
    create_participant,
    create_transcript_segment,
    create_user,
    delete_meeting,
)
from app.services.mailer import generate_followup_drafts, send_email_logs


def _db_available() -> bool:
    try:
        return check_db_connection()
    except SQLAlchemyError:
        return False


@pytest.mark.skipif(not _db_available(), reason="PostgreSQL is not reachable.")
async def test_personalized_email_drafts_filtering_and_send(tmp_path: Path) -> None:
    """Verify per-participant action-item filtering, bot/no-email skip, edit, and MockMailer send."""
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]

    with SessionLocal() as db:
        user = create_user(
            db,
            UserCreate(
                email=f"p7-{suffix}@vinxa.ai",
                password_hash="hash",
                name="Anchal Keshri",
            ),
        )
        from app.core.security import create_access_token

        client.headers.update(
            {"Authorization": f"Bearer {create_access_token(user.id, user.email)}"}
        )
        meeting = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="Q4 Follow-up Sync",
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/p7-test",
                status=MeetingStatus.COMPLETED,
            ),
        )

        p_host = create_participant(
            db,
            ParticipantCreate(
                meeting_id=meeting.id,
                display_name="Anchal Keshri",
                email="anchal@vinxa.ai",
                is_host=True,
            ),
        )
        p_attendee = create_participant(
            db,
            ParticipantCreate(
                meeting_id=meeting.id,
                display_name="Rohan Verma",
                email="rohan@vinxa.ai",
                is_host=False,
            ),
        )
        # Participant without email -> must be skipped
        create_participant(
            db,
            ParticipantCreate(
                meeting_id=meeting.id,
                display_name="Guest Speaker",
                email=None,
            ),
        )
        # Bot -> must be skipped even if email is set
        create_participant(
            db,
            ParticipantCreate(
                meeting_id=meeting.id,
                display_name="Vinxa Notetaker",
                email="bot@vinxa.ai",
            ),
        )

        create_transcript_segment(
            db,
            TranscriptSegmentCreate(
                meeting_id=meeting.id,
                participant_id=p_host.id,
                speaker_name="Anchal Keshri",
                speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                speaker_confidence=0.95,
                start_ms=5000,
                end_ms=9000,
                text="We will launch speaker diarization on Monday.",
            ),
        )
        create_transcript_segment(
            db,
            TranscriptSegmentCreate(
                meeting_id=meeting.id,
                participant_id=p_attendee.id,
                speaker_name="Rohan Verma",
                speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                speaker_confidence=0.95,
                start_ms=10000,
                end_ms=14000,
                text="I will benchmark pgvector latency for Anchal.",
            ),
        )

        db.add(
            Summary(
                meeting_id=meeting.id,
                tldr="Discussed Q4 launch and pgvector latency benchmarks.",
                decisions=[
                    {
                        "text": "Launch speaker diarization on Monday.",
                        "decided_by": "Anchal Keshri",
                        "timestamp_ms": 5000,
                    }
                ],
            )
        )
        db.add(
            ActionItem(
                meeting_id=meeting.id,
                owner_participant_id=p_host.id,
                owner_name="Anchal Keshri",
                description="Publish release notes for Q4 launch",
                priority="high",
                status=ActionItemStatus.OPEN,
            )
        )
        db.add(
            ActionItem(
                meeting_id=meeting.id,
                owner_participant_id=p_attendee.id,
                owner_name="Rohan Verma",
                description="Benchmark pgvector latency and share with Anchal",
                priority="medium",
                status=ActionItemStatus.OPEN,
            )
        )
        db.commit()

        drafts = await generate_followup_drafts(
            db, meeting, llm_client=MockLLMClient(), auto_send_after_meeting=False
        )
        # Only Anchal + Rohan (Guest without email and Bot are skipped)
        assert len(drafts) == 2

        by_email = {d.to_email: d for d in drafts}
        anchal_draft = by_email["anchal@vinxa.ai"]
        rohan_draft = by_email["rohan@vinxa.ai"]

        assert anchal_draft.status == "draft"
        assert anchal_draft.subject == "Q4 Follow-up Sync - your summary and action items"
        assert "as the host of Q4 Follow-up Sync" in anchal_draft.body_html
        assert "Publish release notes for Q4 launch" in anchal_draft.body_html
        # Rohan's item should appear under Items Assigned to Others (mentions Anchal), not Your Action Items
        assert "Ask Vinxa about this meeting" in anchal_draft.body_html
        assert "Unsubscribe" in anchal_draft.body_html

        assert "thanks for joining Q4 Follow-up Sync" in rohan_draft.body_html
        assert "Benchmark pgvector latency and share with Anchal" in rohan_draft.body_html
        assert "Publish release notes for Q4 launch" not in rohan_draft.body_html

        # Test API list + patch + send
        list_resp = client.get(f"/api/meetings/{meeting.id}/emails")
        assert list_resp.status_code == 200
        assert len(list_resp.json()) == 2

        patch_resp = client.patch(
            f"/api/emails/{anchal_draft.id}",
            json={"subject": "Updated Subject - Q4 Follow-up Sync"},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["subject"] == "Updated Subject - Q4 Follow-up Sync"

        mailer = MockMailerClient(output_dir=tmp_path)
        sent_count, failed_count, sent_rows = await send_email_logs(
            db, meeting, email_ids=[anchal_draft.id], mailer_client=mailer
        )
        assert sent_count == 1
        assert failed_count == 0
        assert sent_rows[0].status == "sent"
        assert sent_rows[0].provider_message_id is not None
        assert len(list(tmp_path.glob("*.html"))) == 1
        assert len(list(tmp_path.glob("*.txt"))) == 1

        # Also verify API send endpoint for remaining draft
        send_resp = client.post(f"/api/meetings/{meeting.id}/emails/send")
        assert send_resp.status_code == 200
        assert send_resp.json()["sent_count"] == 1

        delete_meeting(db, meeting)
        db.delete(user)
        db.commit()
