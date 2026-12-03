from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.clients.llm import MockLLMClient
from app.clients.mailer import MockMailerClient
from app.core.security import create_access_token, hash_password
from app.db.session import SessionLocal, check_db_connection
from app.main import app
from app.models.enums import CommitmentStatus, MeetingPlatform, MeetingStatus
from app.models.intelligence import Commitment
from app.schemas.meeting import MeetingCreate
from app.schemas.user import UserCreate
from app.services.commitments import (
    evaluate_commitments_followup,
    extract_commitments_for_meeting,
    mark_overdue_commitments,
    resolve_relative_due_date,
)
from app.services.crud import create_meeting, create_user, delete_meeting
from app.services.insights import generate_meeting_insights
from app.services.mailer import generate_followup_drafts
from app.services.rag.indexer import index_meeting
from app.services.recall_events import process_recall_event_payload


def _db_available() -> bool:
    try:
        return check_db_connection()
    except SQLAlchemyError:
        return False


def _replay_fixture(db: object, bot_id: str, fixture_name: str) -> None:
    root = Path(__file__).resolve().parents[2]
    sample_path = root / "sample_data" / fixture_name
    if not sample_path.exists():
        sample_path = Path("/sample_data") / fixture_name
    events = json.loads(sample_path.read_text(encoding="utf-8"))
    for idx, ev in enumerate(events):
        payload_str = json.dumps(ev).replace("__BOT_ID__", bot_id)
        payload = json.loads(payload_str)
        process_recall_event_payload(
            db,  # type: ignore[arg-type]
            event_id=f"{bot_id}-{idx}",
            payload=payload,
        )


def test_resolve_relative_due_date() -> None:
    monday = date(2026, 11, 23)  # Monday
    assert resolve_relative_due_date("by Friday", monday) == date(2026, 11, 27)
    assert resolve_relative_due_date("by Wednesday", monday) == date(2026, 11, 25)
    assert resolve_relative_due_date("tomorrow", monday) == date(2026, 11, 24)
    assert resolve_relative_due_date("next week", monday) == date(2026, 12, 4)
    assert resolve_relative_due_date(None, monday) is None


@pytest.mark.asyncio
async def test_commitments_three_meetings_lifecycle_brief_mail_chat_and_idempotency() -> None:
    if not _db_available():
        pytest.skip("PostgreSQL is not reachable.")

    client = TestClient(app)
    other_client = TestClient(app)
    mock_llm = MockLLMClient()
    suffix = uuid.uuid4().hex[:8]

    with SessionLocal() as db:
        user = create_user(
            db,
            UserCreate(
                email=f"comm_{suffix}@vinxa.ai",
                password_hash=hash_password("Password123!"),
                name="Anchal Keshri",
            ),
        )
        other_user = create_user(
            db,
            UserCreate(
                email=f"comm_other_{suffix}@vinxa.ai",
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

        m1 = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="Commitment Kickoff (Meeting 1)",
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/c11-aaaa-bbb",
                recall_bot_id=f"bot_c1_{suffix}",
                status=MeetingStatus.IN_CALL,
                started_at=datetime(2026, 11, 23, 10, 0, tzinfo=UTC),
            ),
        )
        m2 = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="Midweek Check-in (Meeting 2)",
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/c22-aaaa-bbb",
                recall_bot_id=f"bot_c2_{suffix}",
                status=MeetingStatus.IN_CALL,
                started_at=datetime(2026, 11, 27, 10, 0, tzinfo=UTC),
            ),
        )
        m3 = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="Release Sync (Meeting 3)",
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/c33-aaaa-bbb",
                recall_bot_id=f"bot_c3_{suffix}",
                status=MeetingStatus.IN_CALL,
                started_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
            ),
        )

        try:
            # 1. Replay Meeting 1 -> extract commitments with relative dates
            _replay_fixture(db, m1.recall_bot_id or "", "commitment_meeting_1.json")
            await generate_meeting_insights(db, m1, llm_client=mock_llm)
            await index_meeting(db, m1, llm_client=mock_llm)
            c1 = await extract_commitments_for_meeting(db, m1, llm_client=mock_llm)
            assert len(c1) == 2

            # Re-processing same meeting must be idempotent (no duplicates)
            c1_again = await extract_commitments_for_meeting(db, m1, llm_client=mock_llm)
            assert len(c1_again) == 2

            by_owner = {c.owner_name: c for c in c1_again}
            rohan_c = by_owner["Rohan Verma"]
            priya_c = by_owner["Priya Nair"]
            assert rohan_c.due_date == date(2026, 11, 27)  # Friday
            assert priya_c.due_date == date(2026, 11, 25)  # Wednesday
            assert rohan_c.status == CommitmentStatus.OPEN
            assert priya_c.status == CommitmentStatus.OPEN

            # 2. Replay Meeting 2 -> Rohan fulfills his promise, Priya's is ignored
            _replay_fixture(db, m2.recall_bot_id or "", "commitment_meeting_2.json")
            await generate_meeting_insights(db, m2, llm_client=mock_llm)
            await index_meeting(db, m2, llm_client=mock_llm)

            # Check pre-meeting brief for Meeting 3 before/after follow-up
            resolved = await evaluate_commitments_followup(db, m2, llm_client=mock_llm)
            assert any(c.id == rohan_c.id for c in resolved)

            db.refresh(rohan_c)
            db.refresh(priya_c)
            assert rohan_c.status == CommitmentStatus.DONE
            assert rohan_c.resolved_in_meeting_id == m2.id
            assert rohan_c.resolved_segment_id is not None
            assert priya_c.status == CommitmentStatus.OPEN

            # 3. Replay Meeting 3 & run overdue job -> Priya's ignored promise becomes overdue
            _replay_fixture(db, m3.recall_bot_id or "", "commitment_meeting_3.json")
            await generate_meeting_insights(db, m3, llm_client=mock_llm)
            await index_meeting(db, m3, llm_client=mock_llm)
            await evaluate_commitments_followup(db, m3, llm_client=mock_llm)

            overdue_count = mark_overdue_commitments(db, today=date(2026, 12, 2))
            assert overdue_count >= 1
            db.refresh(priya_c)
            assert priya_c.status == CommitmentStatus.OVERDUE

            # 4. Pre-meeting brief API for Meeting 3 surfaces Priya's overdue commitment
            brief_res = client.get(f"/api/meetings/{m3.id}/brief")
            assert brief_res.status_code == 200
            brief_data = brief_res.json()
            assert any(c["id"] == str(priya_c.id) for c in brief_data["commitments"])
            assert all(c["id"] != str(rohan_c.id) for c in brief_data["commitments"])

            # Per-user isolation: other_user cannot access m3 brief or commitments
            assert other_client.get(f"/api/meetings/{m3.id}/brief").status_code == 404
            other_list = other_client.get("/api/commitments").json()
            assert all(c["id"] not in {str(rohan_c.id), str(priya_c.id)} for c in other_list)

            # 5. Personalised email draft includes "Pending from Earlier Meetings"
            from app.models.meeting import Participant

            priya_p = db.scalar(
                select(Participant).where(
                    Participant.meeting_id == m3.id,
                    Participant.display_name == "Priya Nair",
                )
            )
            assert priya_p is not None
            priya_p.email = f"priya_{suffix}@vinxa.ai"
            db.commit()

            drafts = await generate_followup_drafts(
                db, m3, llm_client=mock_llm, mailer_client=MockMailerClient()
            )
            assert len(drafts) == 1
            assert "Pending from Earlier Meetings" in drafts[0].body_html
            assert "legal" in drafts[0].body_html.lower()

            # 6. Chat intent queries commitments table first and cites source meeting
            sess_res = client.post(
                "/api/chat/sessions",
                json={"title": "Commitments Chat", "scope": "all", "meeting_ids": []},
            )
            assert sess_res.status_code == 201
            sess_id = sess_res.json()["id"]

            chat_res = client.post(
                f"/api/chat/sessions/{sess_id}/messages",
                json={"content": "Which commitments are overdue?"},
            )
            assert chat_res.status_code == 200
            assert "Priya Nair" in chat_res.text
            assert "Commitment Kickoff" in chat_res.text

            # 7. Manual PATCH /api/commitments/{id} marks Priya's commitment done
            patch_res = client.patch(
                f"/api/commitments/{priya_c.id}",
                json={"status": "done"},
            )
            assert patch_res.status_code == 200
            assert patch_res.json()["status"] == "done"
        finally:
            for m in (m3, m2, m1):
                delete_meeting(db, m)
