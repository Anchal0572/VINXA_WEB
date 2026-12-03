from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.db.session import SessionLocal, check_db_connection
from app.models.enums import MeetingPlatform, MeetingStatus, SpeakerSource
from app.schemas.meeting import (
    ChunkCreate,
    MeetingCreate,
    ParticipantCreate,
    TranscriptSegmentCreate,
)
from app.schemas.user import UserCreate
from app.services.crud import (
    create_chunk,
    create_meeting,
    create_participant,
    create_transcript_segment,
    create_user,
    delete_meeting,
    record_webhook_event_if_new,
    search_chunks_by_text,
    search_chunks_by_vector,
)


def _db_available() -> bool:
    try:
        return check_db_connection()
    except SQLAlchemyError:
        return False


pytestmark = pytest.mark.skipif(
    not _db_available(),
    reason="PostgreSQL database is not reachable for integration tests.",
)


def test_models_vector_and_tsvector_queries() -> None:
    """Verify model CRUD, pgvector cosine search, tsvector search, and webhook idempotency."""
    dim = get_settings().EMBEDDING_DIM
    unique_suffix = uuid.uuid4().hex[:8]

    with SessionLocal() as db:
        user = create_user(
            db,
            UserCreate(
                email=f"test-{unique_suffix}@vinxa.ai",
                password_hash="hashed-password",
                name="Test Engineer",
            ),
        )

        meeting = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="Architecture & Diarization Review",
                platform=MeetingPlatform.ZOOM,
                meeting_url="https://zoom.us/j/123456789",
                status=MeetingStatus.COMPLETED,
            ),
        )

        participant = create_participant(
            db,
            ParticipantCreate(
                meeting_id=meeting.id,
                display_name="Anchal Keshri",
                email="anchal@vinxa.ai",
                is_host=True,
                speaker_label="A",
            ),
        )

        segment = create_transcript_segment(
            db,
            TranscriptSegmentCreate(
                meeting_id=meeting.id,
                participant_id=participant.id,
                speaker_name="Anchal Keshri",
                speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                speaker_confidence=0.97,
                start_ms=1000,
                end_ms=4500,
                text="We need accurate speaker diarization for overlapping speech.",
            ),
        )

        embedding = [0.0] * dim
        embedding[0] = 1.0
        chunk = create_chunk(
            db,
            ChunkCreate(
                meeting_id=meeting.id,
                segment_ids=[segment.id],
                speaker_names=["Anchal Keshri"],
                start_ms=1000,
                end_ms=4500,
                text="We need accurate speaker diarization for overlapping speech.",
                embedding=embedding,
                token_count=9,
            ),
        )

        # Cosine similarity query via pgvector
        query_vec = [0.0] * dim
        query_vec[0] = 1.0
        vec_results = search_chunks_by_vector(db, query_vec, limit=5, meeting_id=meeting.id)
        assert len(vec_results) == 1
        matched_chunk, distance = vec_results[0]
        assert matched_chunk.id == chunk.id
        assert distance < 0.01

        # Full-text search query via tsvector + GIN index
        fts_results = search_chunks_by_text(
            db, "diarization overlapping", limit=5, meeting_id=meeting.id
        )
        assert len(fts_results) == 1
        assert fts_results[0].id == chunk.id

        # Idempotent webhook recording
        event_id = f"evt-{unique_suffix}"
        _, is_new_first = record_webhook_event_if_new(
            db, provider="recall", event_id=event_id, event_type="bot.done", payload={"ok": True}
        )
        _, is_new_second = record_webhook_event_if_new(
            db, provider="recall", event_id=event_id, event_type="bot.done", payload={"ok": True}
        )
        assert is_new_first is True
        assert is_new_second is False

        # Cleanup
        delete_meeting(db, meeting)
        db.delete(user)
        db.commit()
