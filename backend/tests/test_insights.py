from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.clients.llm import LLMClientBase, MockLLMClient
from app.db.session import SessionLocal, check_db_connection
from app.main import app
from app.models.enums import ActionItemStatus, MeetingPlatform, MeetingStatus, SpeakerSource
from app.models.meeting import Participant
from app.schemas.insights import MeetingInsightsOutput
from app.schemas.meeting import MeetingCreate, ParticipantCreate, TranscriptSegmentCreate
from app.schemas.user import UserCreate
from app.services.crud import (
    create_meeting,
    create_participant,
    create_transcript_segment,
    create_user,
    delete_meeting,
)
from app.services.insights import generate_meeting_insights, match_owner_participant


def _db_available() -> bool:
    try:
        return check_db_connection()
    except SQLAlchemyError:
        return False


class _FlakyJSONLLM(LLMClientBase):
    """Returns malformed JSON on first call, then valid MeetingInsightsOutput JSON."""

    def __init__(self) -> None:
        self.calls = 0

    async def generate_text(
        self,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.2,
    ) -> str:
        self.calls += 1
        if self.calls == 1:
            return "{not valid json"
        return json.dumps(
            {
                "tldr": "Short summary after retry.",
                "key_points": [],
                "topics": [],
                "decisions": [],
                "action_items": [],
                "open_questions": [],
                "risks_or_blockers": [],
                "sentiment": {"overall": "neutral", "score": 0.5, "by_speaker": []},
            }
        )

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [[0.0] * 4 for _ in texts]


class _SpyMapReduceLLM(MockLLMClient):
    """Tracks section-level map calls vs final reduce JSON call."""

    def __init__(self) -> None:
        super().__init__()
        self.map_calls = 0

    async def generate_text(
        self,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.2,
    ) -> str:
        if "Summarize this meeting section" in prompt:
            self.map_calls += 1
        return await super().generate_text(prompt, system_prompt, temperature)


async def test_mock_llm_schema_validation_and_embeddings() -> None:
    """MockLLMClient produces valid MeetingInsightsOutput JSON and normalized embeddings."""
    llm = MockLLMClient(embedding_dim=8)
    result = await llm.generate_json(
        prompt="[5000ms - 8500ms] Rohan Verma: I'll ship the pgvector retriever by Friday.",
        schema=MeetingInsightsOutput,
        system_prompt="MeetingInsightsOutput",
    )
    assert isinstance(result, MeetingInsightsOutput)
    assert len(result.action_items) >= 1
    assert result.action_items[0].owner_name == "Rohan Verma"

    vecs = await llm.embed_texts(["hello world", "speaker diarization"])
    assert len(vecs) == 2
    assert len(vecs[0]) == 8


async def test_generate_json_retries_on_malformed_json() -> None:
    """generate_json retries when LLM outputs invalid JSON and succeeds on valid retry."""
    flaky = _FlakyJSONLLM()
    result = await flaky.generate_json("Summarize", schema=MeetingInsightsOutput)
    assert flaky.calls == 2
    assert result.tldr == "Short summary after retry."


def test_fuzzy_owner_matching() -> None:
    """match_owner_participant matches first names and typos, returning None for unknown."""
    p1 = Participant(id=uuid.uuid4(), meeting_id=uuid.uuid4(), display_name="Anchal Keshri")
    p2 = Participant(id=uuid.uuid4(), meeting_id=uuid.uuid4(), display_name="Rohan Verma")
    participants = [p1, p2]

    assert match_owner_participant("Rohan", participants) == p2
    assert match_owner_participant("Anchl Keshri", participants) == p1
    assert match_owner_participant("External Vendor", participants) is None


@pytest.mark.skipif(not _db_available(), reason="PostgreSQL is not reachable.")
async def test_insights_mapreduce_persistence_and_api() -> None:
    """Verify map-reduce summarization, DB persistence, and summary/action-item endpoints."""
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]

    with SessionLocal() as db:
        user = create_user(
            db,
            UserCreate(
                email=f"p5-{suffix}@vinxa.ai",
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
                title="Phase 5 Insights Sync",
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/p5-test",
                status=MeetingStatus.PROCESSING,
            ),
        )
        p_anchal = create_participant(
            db, ParticipantCreate(meeting_id=meeting.id, display_name="Anchal Keshri")
        )
        p_rohan = create_participant(
            db, ParticipantCreate(meeting_id=meeting.id, display_name="Rohan Verma")
        )

        create_transcript_segment(
            db,
            TranscriptSegmentCreate(
                meeting_id=meeting.id,
                participant_id=p_anchal.id,
                speaker_name="Anchal Keshri",
                speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                speaker_confidence=0.95,
                start_ms=1000,
                end_ms=4500,
                text="Welcome everyone, let us finalize the speaker diarization release.",
            ),
        )
        create_transcript_segment(
            db,
            TranscriptSegmentCreate(
                meeting_id=meeting.id,
                participant_id=p_rohan.id,
                speaker_name="Rohan Verma",
                speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                speaker_confidence=0.95,
                start_ms=5000,
                end_ms=9000,
                text="I'll ship the pgvector hybrid retriever by Friday.",
            ),
        )

        spy_llm = _SpyMapReduceLLM()
        # Force map-reduce with small max_chars_per_chunk
        summary, items = await generate_meeting_insights(
            db, meeting, llm_client=spy_llm, max_chars_per_chunk=80
        )

        assert spy_llm.map_calls >= 2
        assert summary.tldr
        assert len(items) >= 1
        assert items[0].owner_participant_id == p_rohan.id
        assert items[0].source_segment_id is not None
        assert meeting.status == MeetingStatus.COMPLETED

        # Verify API endpoints
        sum_resp = client.get(f"/api/meetings/{meeting.id}/summary")
        assert sum_resp.status_code == 200
        assert sum_resp.json()["tldr"] == summary.tldr

        ai_resp = client.get(f"/api/action-items?meeting_id={meeting.id}&status=open")
        assert ai_resp.status_code == 200
        assert len(ai_resp.json()) >= 1

        item_id = ai_resp.json()[0]["id"]
        patch_resp = client.patch(
            f"/api/action-items/{item_id}",
            json={"status": ActionItemStatus.DONE.value},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["status"] == "done"

        regen_resp = client.post(f"/api/meetings/{meeting.id}/regenerate-summary")
        assert regen_resp.status_code == 200

        delete_meeting(db, meeting)
        db.delete(user)
        db.commit()
