from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.clients.llm import MockLLMClient
from app.clients.mailer import MockMailerClient
from app.clients.recall import RecallClient
from app.core.security import create_access_token, hash_password
from app.db.session import SessionLocal, check_db_connection
from app.main import app
from app.models.enums import MeetingPlatform, MeetingStatus
from app.models.intelligence import Chunk
from app.models.meeting import Participant, TranscriptSegment
from app.schemas.meeting import MeetingCreate, ParticipantCreate
from app.schemas.user import UserCreate
from app.services.crud import (
    create_meeting,
    create_participant,
    create_user,
    delete_meeting,
)
from app.services.insights import generate_meeting_insights
from app.services.mailer import generate_followup_drafts
from app.services.multilingual import (
    build_language_instruction,
    detect_text_language,
    map_meeting_language_to_deepgram,
)
from app.services.pii import decrypt_pii_text, encrypt_pii_text, redact_pii_text
from app.services.rag.indexer import index_meeting
from app.services.recall_events import process_recall_event_payload


def _db_available() -> bool:
    try:
        return check_db_connection()
    except SQLAlchemyError:
        return False


def test_multilingual_config_and_prompts() -> None:
    assert map_meeting_language_to_deepgram("auto") == "multi"
    assert map_meeting_language_to_deepgram("hinglish") == "multi"
    assert map_meeting_language_to_deepgram("hi") == "hi"
    assert map_meeting_language_to_deepgram("en") == "en"

    recall = RecallClient(api_key="test", base_url="https://us-west-2.recall.ai/api/v1")
    cfg = recall._default_recording_config(language="hinglish")
    assert cfg["transcript"]["provider"]["deepgram_streaming"]["language"] == "multi"

    inst = build_language_instruction("hinglish")
    assert "Roman script" in inst
    assert "Preserve names, numbers and technical terms exactly as spoken." in inst
    assert detect_text_language("Bhai aaj pgvector deploy karna hai") == "hi-en"


def test_pii_redaction_and_false_positives() -> None:
    sample = (
        "Call me at +91 9876543210 or email anchal@example.com. "
        "My PAN is ABCDE1234F, Aadhaar 2345 6789 0123, card 4111-2222-3333-4444. "
        "Target year is 2024 with 500ms latency and $29 tier."
    )
    redacted = redact_pii_text(sample)
    assert "[PHONE]" in redacted
    assert "[EMAIL]" in redacted
    assert "[PAN]" in redacted
    assert "[AADHAAR]" in redacted
    assert "[CARD]" in redacted
    # False-positive checks: plain numbers, years, latency, prices must NOT be redacted
    assert "2024" in redacted
    assert "500ms" in redacted
    assert "$29" in redacted

    # Encryption at rest roundtrip
    enc = encrypt_pii_text(sample)
    assert sample not in enc
    assert decrypt_pii_text(enc) == sample


@pytest.mark.asyncio
async def test_hinglish_health_unanswered_and_pii_end_to_end() -> None:
    if not _db_available():
        pytest.skip("PostgreSQL is not reachable.")

    client = TestClient(app)
    mock_llm = MockLLMClient()
    suffix = uuid.uuid4().hex[:8]

    with SessionLocal() as db:
        user = create_user(
            db,
            UserCreate(
                email=f"p13_{suffix}@vinxa.ai",
                password_hash=hash_password("Password123!"),
                name="Anchal Keshri",
            ),
        )
        client.headers.update(
            {"Authorization": f"Bearer {create_access_token(user.id, user.email)}"}
        )

        # Update global settings via API
        s_res = client.patch(
            "/api/auth/settings",
            json={
                "output_language": "hinglish",
                "pii_redaction_enabled": True,
                "pii_keep_original": True,
            },
        )
        assert s_res.status_code == 200
        assert s_res.json()["output_language"] == "hinglish"

        # 1. Hinglish mock meeting replay
        bot_id = f"bot_hi_{suffix}"
        m_hi = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="Hinglish pgvector Sync",
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/hin-g123-456",
                recall_bot_id=bot_id,
                status=MeetingStatus.IN_CALL,
                language="hinglish",
                pii_redaction_enabled=False,
            ),
        )
        # 2. PII-redacted meeting
        m_pii = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="PII Redaction Sync",
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/pii-1234-567",
                recall_bot_id=f"bot_pii_{suffix}",
                status=MeetingStatus.IN_CALL,
                pii_redaction_enabled=True,
                pii_keep_original=True,
            ),
        )
        try:
            root = Path(__file__).resolve().parents[2]
            sample_path = root / "sample_data" / "mock_meeting_hinglish.json"
            if not sample_path.exists():
                sample_path = Path("/sample_data") / "mock_meeting_hinglish.json"
            events = json.loads(sample_path.read_text(encoding="utf-8"))
            for idx, ev in enumerate(events):
                payload = json.loads(json.dumps(ev).replace("__BOT_ID__", bot_id))
                process_recall_event_payload(db, f"{bot_id}-{idx}", payload)

            summary, _ = await generate_meeting_insights(db, m_hi, llm_client=mock_llm)
            assert "Anchal" in summary.tldr or "Rohan" in summary.tldr or "Priya" in summary.tldr
            assert summary.detailed is not None
            unanswered = summary.detailed.get("unanswered_questions", [])
            assert len(unanswered) >= 1
            assert unanswered[0]["asker"] == "Priya Nair"
            assert "2026" in unanswered[0]["quote"]

            # Health score persisted in meetings.health JSONB
            db.refresh(m_hi)
            assert m_hi.health is not None
            assert 0 <= m_hi.health["health_score"] <= 100
            assert "participation_balance" in m_hi.health["breakdown"]
            assert "length_vs_agenda" in m_hi.health["breakdown"]

            # Personalised email includes Unanswered Questions
            priya_p = db.scalar(
                select(Participant).where(
                    Participant.meeting_id == m_hi.id,
                    Participant.display_name == "Priya Nair",
                )
            )
            if priya_p is None:
                priya_p = create_participant(
                    db,
                    ParticipantCreate(
                        meeting_id=m_hi.id,
                        display_name="Priya Nair",
                        email=f"priya_{suffix}@vinxa.ai",
                    ),
                )
            else:
                priya_p.email = f"priya_{suffix}@vinxa.ai"
                db.commit()

            drafts = await generate_followup_drafts(
                db, m_hi, llm_client=mock_llm, mailer_client=MockMailerClient()
            )
            assert len(drafts) == 1
            assert "Unanswered Questions" in drafts[0].body_html

            # PII redaction during ingestion (BEFORE embedding & LLM)
            process_recall_event_payload(
                db,
                event_id=f"pii-evt-{suffix}",
                payload={
                    "event": "transcript.data",
                    "data": {
                        "bot": {"id": m_pii.recall_bot_id},
                        "data": {
                            "participant": {"id": "p1", "name": "Anchal Keshri"},
                            "words": [
                                {
                                    "text": "Reach",
                                    "start_timestamp": {"relative": 1.0},
                                    "end_timestamp": {"relative": 1.3},
                                },
                                {
                                    "text": "9876543210",
                                    "start_timestamp": {"relative": 1.3},
                                    "end_timestamp": {"relative": 1.8},
                                },
                                {
                                    "text": "in",
                                    "start_timestamp": {"relative": 1.8},
                                    "end_timestamp": {"relative": 2.0},
                                },
                                {
                                    "text": "2024.",
                                    "start_timestamp": {"relative": 2.0},
                                    "end_timestamp": {"relative": 2.4},
                                },
                            ],
                        },
                    },
                },
            )
            seg = db.scalar(
                select(TranscriptSegment).where(TranscriptSegment.meeting_id == m_pii.id)
            )
            assert seg is not None
            assert "[PHONE]" in seg.text
            assert "9876543210" not in seg.text
            assert "2024" in seg.text
            assert seg.encrypted_original_text is not None
            assert "9876543210" in decrypt_pii_text(seg.encrypted_original_text)

            await index_meeting(db, m_pii, llm_client=mock_llm)
            chunk = db.scalar(select(Chunk).where(Chunk.meeting_id == m_pii.id))
            assert chunk is not None
            assert "9876543210" not in chunk.text
        finally:
            for m in (m_pii, m_hi):
                delete_meeting(db, m)
