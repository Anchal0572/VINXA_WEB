from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import select

from app.clients.llm import MockLLMClient
from app.core.logging import configure_logging, get_logger
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.enums import MeetingPlatform, MeetingStatus, SpeakerSource
from app.models.meeting import Meeting
from app.schemas.meeting import MeetingCreate, ParticipantCreate, TranscriptSegmentCreate
from app.schemas.user import UserCreate
from app.services.commitments import (
    evaluate_commitments_followup,
    extract_commitments_for_meeting,
    mark_overdue_commitments,
)
from app.services.crud import (
    create_meeting,
    create_participant,
    create_transcript_segment,
    create_user,
    get_user_by_email,
)
from app.services.insights import generate_meeting_insights
from app.services.rag.indexer import index_meeting
from app.services.recall_events import process_recall_event_payload

configure_logging()
logger = get_logger(__name__)

DEMO_EMAIL = "demo@vinxa.ai"


def _sample_dir() -> Path:
    root = Path(__file__).resolve().parents[3] / "sample_data"
    if root.exists():
        return root
    return Path("/sample_data")


def _replay_file(db: object, bot_id: str, filename: str) -> None:
    path = _sample_dir() / filename
    events = json.loads(path.read_text(encoding="utf-8"))
    for idx, ev in enumerate(events):
        payload = json.loads(json.dumps(ev).replace("__BOT_ID__", bot_id))
        process_recall_event_payload(db, f"{bot_id}-{idx}", payload)  # type: ignore[arg-type]


async def _seed_async() -> None:
    llm = MockLLMClient()
    with SessionLocal() as db:
        user = get_user_by_email(db, DEMO_EMAIL)
        if user is None:
            user = create_user(
                db,
                UserCreate(
                    email=DEMO_EMAIL,
                    password_hash=hash_password("DemoPass123!"),
                    name="Anchal Keshri",
                ),
            )
            logger.info("Seeded demo user id=%s email=%s", user.id, user.email)

        existing_titles = set(
            db.scalars(select(Meeting.title).where(Meeting.owner_id == user.id)).all()
        )

        # 1. Meeting 1: Kickoff with promises + initial pricing decision ($29/seat)
        t1 = "Demo 1: Q4 Kickoff & Budget Commitments"
        if t1 not in existing_titles:
            bot1 = f"seed_m1_{uuid.uuid4().hex[:6]}"
            m1 = create_meeting(
                db,
                MeetingCreate(
                    owner_id=user.id,
                    title=t1,
                    platform=MeetingPlatform.MEET,
                    meeting_url="https://meet.google.com/dem-o001-vin",
                    recall_bot_id=bot1,
                    status=MeetingStatus.IN_CALL,
                    language="en",
                    started_at=datetime(2026, 11, 23, 10, 0, tzinfo=UTC),
                ),
            )
            _replay_file(db, bot1, "commitment_meeting_1.json")
            p_vikram = create_participant(
                db, ParticipantCreate(meeting_id=m1.id, display_name="Vikram Singh")
            )
            create_transcript_segment(
                db,
                TranscriptSegmentCreate(
                    meeting_id=m1.id,
                    participant_id=p_vikram.id,
                    speaker_name="Vikram Singh",
                    speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                    start_ms=22000,
                    end_ms=26000,
                    text="We decided on $29 per seat for the Starter tier.",
                    is_final=True,
                ),
            )
            await generate_meeting_insights(db, m1, llm_client=llm)
            await index_meeting(db, m1, llm_client=llm)
            await extract_commitments_for_meeting(db, m1, llm_client=llm)

        # 2. Meeting 2: Midweek Sync (Rohan fulfills promise -> done; Priya's ignored)
        t2 = "Demo 2: Midweek Engineering Sync"
        if t2 not in existing_titles:
            bot2 = f"seed_m2_{uuid.uuid4().hex[:6]}"
            m2 = create_meeting(
                db,
                MeetingCreate(
                    owner_id=user.id,
                    title=t2,
                    platform=MeetingPlatform.MEET,
                    meeting_url="https://meet.google.com/dem-o002-vin",
                    recall_bot_id=bot2,
                    status=MeetingStatus.IN_CALL,
                    language="en",
                    started_at=datetime(2026, 11, 27, 10, 0, tzinfo=UTC),
                ),
            )
            _replay_file(db, bot2, "commitment_meeting_2.json")
            await generate_meeting_insights(db, m2, llm_client=llm)
            await index_meeting(db, m2, llm_client=llm)
            await extract_commitments_for_meeting(db, m2, llm_client=llm)
            await evaluate_commitments_followup(db, m2, llm_client=llm)

        # 3. Meeting 3: Heavy-Overlap Architecture Debate
        t3 = "Demo 3: Heavy-Overlap Architecture Debate"
        if t3 not in existing_titles:
            bot3 = f"seed_m3_{uuid.uuid4().hex[:6]}"
            m3 = create_meeting(
                db,
                MeetingCreate(
                    owner_id=user.id,
                    title=t3,
                    platform=MeetingPlatform.ZOOM,
                    meeting_url="https://zoom.us/j/987654321",
                    recall_bot_id=bot3,
                    status=MeetingStatus.IN_CALL,
                    language="en",
                    started_at=datetime(2026, 11, 28, 11, 0, tzinfo=UTC),
                ),
            )
            _replay_file(db, bot3, "mock_meeting_overlap.json")
            await generate_meeting_insights(db, m3, llm_client=llm)
            await index_meeting(db, m3, llm_client=llm)

        # 4. Meeting 4: Hinglish pgvector & Latency Review
        t4 = "Demo 4: Hinglish pgvector & Latency Review"
        if t4 not in existing_titles:
            bot4 = f"seed_m4_{uuid.uuid4().hex[:6]}"
            m4 = create_meeting(
                db,
                MeetingCreate(
                    owner_id=user.id,
                    title=t4,
                    platform=MeetingPlatform.MEET,
                    meeting_url="https://meet.google.com/dem-o004-hin",
                    recall_bot_id=bot4,
                    status=MeetingStatus.IN_CALL,
                    language="hinglish",
                    started_at=datetime(2026, 11, 29, 14, 0, tzinfo=UTC),
                ),
            )
            _replay_file(db, bot4, "mock_meeting_hinglish.json")
            await generate_meeting_insights(db, m4, llm_client=llm)
            await index_meeting(db, m4, llm_client=llm)

        # 5. Meeting 5: Pricing Reversal (Contradicts Demo 1's $29/seat decision)
        t5 = "Demo 5: Pricing Reversal & Launch Sync"
        if t5 not in existing_titles:
            m5 = create_meeting(
                db,
                MeetingCreate(
                    owner_id=user.id,
                    title=t5,
                    platform=MeetingPlatform.TEAMS,
                    meeting_url="https://teams.microsoft.com/l/meetup-join/demo5",
                    status=MeetingStatus.COMPLETED,
                    language="en",
                    started_at=datetime(2026, 11, 30, 15, 0, tzinfo=UTC),
                ),
            )
            p_neha = create_participant(
                db, ParticipantCreate(meeting_id=m5.id, display_name="Neha Gupta", is_host=True)
            )
            p_rohan = create_participant(
                db, ParticipantCreate(meeting_id=m5.id, display_name="Rohan Verma")
            )
            create_transcript_segment(
                db,
                TranscriptSegmentCreate(
                    meeting_id=m5.id,
                    participant_id=p_neha.id,
                    speaker_name="Neha Gupta",
                    speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                    start_ms=5000,
                    end_ms=11000,
                    text="We decided to update Starter tier pricing from $29 to $39 per seat.",
                    is_final=True,
                ),
            )
            create_transcript_segment(
                db,
                TranscriptSegmentCreate(
                    meeting_id=m5.id,
                    participant_id=p_rohan.id,
                    speaker_name="Rohan Verma",
                    speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                    start_ms=14000,
                    end_ms=19000,
                    text="Should we grandfather existing beta teams at $29?",
                    is_final=True,
                ),
            )
            await generate_meeting_insights(db, m5, llm_client=llm)
            await index_meeting(db, m5, llm_client=llm)

        # 6. Meeting 6: Pre-Release Check-in (surfaces Priya's overdue commitment)
        t6 = "Demo 6: Pre-Release Check-in"
        if t6 not in existing_titles:
            bot6 = f"seed_m6_{uuid.uuid4().hex[:6]}"
            m6 = create_meeting(
                db,
                MeetingCreate(
                    owner_id=user.id,
                    title=t6,
                    platform=MeetingPlatform.MEET,
                    meeting_url="https://meet.google.com/dem-o006-rel",
                    recall_bot_id=bot6,
                    status=MeetingStatus.IN_CALL,
                    language="en",
                    started_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
                ),
            )
            _replay_file(db, bot6, "commitment_meeting_3.json")
            await generate_meeting_insights(db, m6, llm_client=llm)
            await index_meeting(db, m6, llm_client=llm)
            await evaluate_commitments_followup(db, m6, llm_client=llm)

        overdue = mark_overdue_commitments(db, today=date(2026, 12, 2))
        logger.info("Seed complete; overdue commitments=%d", overdue)


def seed_database() -> None:
    """Seed 6 realistic demo meetings with commitments, overlap, Hinglish, and contradictions."""
    asyncio.run(_seed_async())


if __name__ == "__main__":
    seed_database()
