from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.clients.llm import MockLLMClient
from app.db.session import SessionLocal, check_db_connection
from app.main import app
from app.models.enums import ChatScope, MeetingPlatform, MeetingStatus, SpeakerSource
from app.models.meeting import Meeting
from app.schemas.meeting import MeetingCreate, ParticipantCreate, TranscriptSegmentCreate
from app.schemas.user import UserCreate
from app.services.crud import (
    create_meeting,
    create_participant,
    create_transcript_segment,
    create_user,
    delete_meeting,
)
from app.services.rag.generator import format_citation_label, generate_rag_answer
from app.services.rag.indexer import build_speaker_turn_chunks, index_meeting
from app.services.rag.retriever import (
    extract_speaker_hint,
    parse_date_filters,
    reciprocal_rank_fusion,
    retrieve_context,
)
from app.services.transcript.turns import MergedTurn

QA_PATH = Path(__file__).resolve().parents[2] / "sample_data" / "qa_pairs.json"
if not QA_PATH.exists():
    QA_PATH = Path("/sample_data/qa_pairs.json")
QA_PAIRS = json.loads(QA_PATH.read_text(encoding="utf-8"))


def _db_available() -> bool:
    try:
        return check_db_connection()
    except SQLAlchemyError:
        return False


def test_speaker_turn_chunking_overlap_and_context() -> None:
    """Chunking groups whole speaker turns with 1-turn overlap and contextual header."""
    meeting = Meeting(
        id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        title="Pricing & Architecture Sync",
        platform=MeetingPlatform.MEET,
        meeting_url="https://meet.google.com/x",
        created_at=datetime(2026, 11, 30, 10, 0, tzinfo=UTC),
    )
    ov_id = uuid.uuid4()
    turns = [
        MergedTurn(
            segment_ids=[uuid.uuid4()],
            participant_id=None,
            speaker_name="Anchal Keshri",
            speaker_source=SpeakerSource.PARTICIPANT_STREAM,
            speaker_confidence=0.95,
            start_ms=5000,
            end_ms=10000,
            text=" ".join(["word"] * 120),
        ),
        MergedTurn(
            segment_ids=[uuid.uuid4()],
            participant_id=None,
            speaker_name="Priya Nair",
            speaker_source=SpeakerSource.PARTICIPANT_STREAM,
            speaker_confidence=0.95,
            start_ms=11000,
            end_ms=16000,
            text=" ".join(["pricing"] * 120),
            is_overlap=True,
            overlap_group_id=ov_id,
        ),
        MergedTurn(
            segment_ids=[uuid.uuid4()],
            participant_id=None,
            speaker_name="Rohan Verma",
            speaker_source=SpeakerSource.PARTICIPANT_STREAM,
            speaker_confidence=0.95,
            start_ms=12000,
            end_ms=17000,
            text=" ".join(["vector"] * 120),
            is_overlap=True,
            overlap_group_id=ov_id,
        ),
    ]

    pairs = build_speaker_turn_chunks(meeting, turns, target_min_tokens=150, target_max_tokens=220)
    assert len(pairs) >= 2
    assert pairs[0][1].startswith("Meeting: Pricing & Architecture Sync | Date: 2026-11-30")
    # Overlap group turns stay together in chunk 2
    assert "Priya Nair" in pairs[1][0].speaker_names
    assert "Rohan Verma" in pairs[1][0].speaker_names


def test_rrf_fusion_and_filter_parsing() -> None:
    """Verify RRF ranking, relative date filter parsing, speaker hint, and citation label."""
    id_a, id_b, id_c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    fused = reciprocal_rank_fusion([[id_a, id_b], [id_b, id_c]], k=60)
    assert fused[id_b] > fused[id_a] > fused[id_c]

    ref = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
    d_from, d_to = parse_date_filters("What did Priya say yesterday?", now=ref)
    assert d_from == datetime(2026, 11, 29, 0, 0, tzinfo=UTC)
    assert d_to == datetime(2026, 11, 30, 0, 0, tzinfo=UTC)

    d_week_from, _ = parse_date_filters("Summarize last week meetings", now=ref)
    assert d_week_from == datetime(2026, 11, 23, 0, 0, tzinfo=UTC)

    assert extract_speaker_hint("What did Priya decide about pricing?") == "Priya"
    assert (
        format_citation_label("Pricing Sync", "Priya Nair", 65000)
        == "[Pricing Sync - Priya Nair - 01:05]"
    )


@pytest.mark.skipif(not _db_available(), reason="PostgreSQL is not reachable.")
async def test_rag_qa_pairs_and_chat_search_apis() -> None:
    """Integration test: index mock meetings, run 10 Q&A pairs, and test chat SSE + search API."""
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]
    mock_llm = MockLLMClient()

    with SessionLocal() as db:
        user = create_user(
            db,
            UserCreate(
                email=f"p6-{suffix}@vinxa.ai",
                password_hash="hash",
                name="Anchal Keshri",
            ),
        )
        from app.core.security import create_access_token

        client.headers.update(
            {"Authorization": f"Bearer {create_access_token(user.id, user.email)}"}
        )
        m1 = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="Pricing & GTM Review",
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/p6-pricing",
                status=MeetingStatus.COMPLETED,
            ),
        )
        m2 = create_meeting(
            db,
            MeetingCreate(
                owner_id=user.id,
                title="Engineering Diarization Sync",
                platform=MeetingPlatform.ZOOM,
                meeting_url="https://zoom.us/j/666666",
                status=MeetingStatus.COMPLETED,
            ),
        )

        p_priya = create_participant(
            db, ParticipantCreate(meeting_id=m1.id, display_name="Priya Nair")
        )
        p_anchal = create_participant(
            db, ParticipantCreate(meeting_id=m2.id, display_name="Anchal Keshri")
        )
        p_rohan = create_participant(
            db, ParticipantCreate(meeting_id=m2.id, display_name="Rohan Verma")
        )

        m1_lines = [
            (
                p_priya,
                "Priya Nair",
                10000,
                15000,
                "We decided on $29 per seat for the starter tier pricing.",
            ),
            (
                p_priya,
                "Priya Nair",
                20000,
                25000,
                "Enterprise customers get a 20% annual billing discount.",
            ),
            (
                p_priya,
                "Priya Nair",
                30000,
                34000,
                "I will also finalize the demo deck by Thursday.",
            ),
        ]
        for p, name, s_ms, e_ms, txt in m1_lines:
            create_transcript_segment(
                db,
                TranscriptSegmentCreate(
                    meeting_id=m1.id,
                    participant_id=p.id,
                    speaker_name=name,
                    speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                    speaker_confidence=0.95,
                    start_ms=s_ms,
                    end_ms=e_ms,
                    text=txt,
                ),
            )

        m2_lines = [
            (p_anchal, "Anchal Keshri", 5000, 9000, "Our retrieval latency target is under 200ms."),
            (
                p_rohan,
                "Rohan Verma",
                10000,
                14000,
                "I am using pgvector with an HNSW index for hybrid search.",
            ),
            (p_rohan, "Rohan Verma", 15000, 19000, "Deepgram is our default STT provider."),
            (
                p_anchal,
                "Anchal Keshri",
                20000,
                24000,
                "We chose Resend for personalised follow-up emails.",
            ),
            (
                p_rohan,
                "Rohan Verma",
                25000,
                29000,
                "Recall webhooks are verified via Svix HMAC signatures.",
            ),
            (
                p_anchal,
                "Anchal Keshri",
                30000,
                35000,
                "Short backchannel acknowledgements should never split the main speaker sentence.",
            ),
        ]
        for p, name, s_ms, e_ms, txt in m2_lines:
            create_transcript_segment(
                db,
                TranscriptSegmentCreate(
                    meeting_id=m2.id,
                    participant_id=p.id,
                    speaker_name=name,
                    speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                    speaker_confidence=0.95,
                    start_ms=s_ms,
                    end_ms=e_ms,
                    text=txt,
                ),
            )

        # Idempotent indexing
        c1 = await index_meeting(
            db, m1, llm_client=mock_llm, target_min_tokens=15, target_max_tokens=40
        )
        c1_again = await index_meeting(
            db, m1, llm_client=mock_llm, target_min_tokens=15, target_max_tokens=40
        )
        c2 = await index_meeting(
            db, m2, llm_client=mock_llm, target_min_tokens=15, target_max_tokens=40
        )
        assert c1 == c1_again >= 1
        assert c2 >= 1

        # Run first 10 Q&A pairs scoped to [m1.id, m2.id]
        for qa in QA_PAIRS[:10]:
            retrieval = await retrieve_context(
                db=db,
                question=qa["question"],
                scope=ChatScope.SELECTED,
                meeting_ids=[m1.id, m2.id],
                llm_client=mock_llm,
            )
            ans = await generate_rag_answer(qa["question"], retrieval, llm_client=mock_llm)
            if qa["expect_not_found"]:
                assert "couldn't find" in ans.answer.lower()
                assert ans.citations == []
            else:
                assert len(ans.citations) >= 1
                assert any(c.speaker == qa["expected_speaker"] for c in ans.citations)
                lowered = ans.answer.lower()
                assert any(kw in lowered for kw in qa["expected_keywords"])

        # Test Chat Session + SSE Message + Search APIs
        sess_resp = client.post(
            "/api/chat/sessions",
            json={
                "title": "Pricing Q&A",
                "scope": "selected",
                "meeting_ids": [str(m1.id), str(m2.id)],
            },
        )
        assert sess_resp.status_code == 201
        sess_id = sess_resp.json()["id"]

        msg_resp = client.post(
            f"/api/chat/sessions/{sess_id}/messages",
            json={"content": "What did Priya decide about pricing?"},
        )
        assert msg_resp.status_code == 200
        assert "event: token" in msg_resp.text
        assert "event: done" in msg_resp.text
        assert "Priya Nair" in msg_resp.text

        detail_resp = client.get(f"/api/chat/sessions/{sess_id}")
        assert detail_resp.status_code == 200
        assert len(detail_resp.json()["messages"]) == 2

        search_resp = client.post("/api/search?q=pgvector")
        assert search_resp.status_code == 200
        assert search_resp.json()["total"] >= 1

        delete_meeting(db, m1)
        delete_meeting(db, m2)
        db.delete(user)
        db.commit()
