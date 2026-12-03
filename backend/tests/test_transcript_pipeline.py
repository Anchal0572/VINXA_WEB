from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import SessionLocal, check_db_connection
from app.main import app
from app.models.enums import MeetingPlatform, MeetingStatus, SpeakerSource
from app.models.meeting import OverlapGroup, TranscriptSegment
from app.schemas.meeting import MeetingCreate
from app.schemas.user import UserCreate
from app.services.crud import create_meeting, create_user, delete_meeting
from app.services.transcript.ingestion import (
    ingest_realtime_utterance,
    reconcile_and_finalize_transcript,
)
from app.services.transcript.overlap import SegmentLike, detect_and_resolve_overlaps
from app.services.transcript.speaker_resolution import (
    ActiveSpeakerWindow,
    ParticipantRecord,
    RawUtterance,
    SpeakerResolver,
)
from app.services.transcript.turns import (
    TurnInput,
    compute_meeting_stats,
    merge_segments_into_turns,
)

FIXTURES_PATH = Path(__file__).resolve().parents[2] / "sample_data" / "transcript_fixtures.json"
if not FIXTURES_PATH.exists():
    FIXTURES_PATH = Path("/sample_data/transcript_fixtures.json")

FIXTURES = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))


def _db_available() -> bool:
    try:
        return check_db_connection()
    except SQLAlchemyError:
        return False


def test_speaker_resolution_all_fixtures() -> None:
    """Verify speaker resolution accuracy across perfect, mixed, shared-device, and rejoin fixtures."""
    total = 0
    correct = 0

    # 1. Perfect streams + bot exclusion
    f1 = FIXTURES["perfect_streams"]
    resolver1 = SpeakerResolver([ParticipantRecord(id=None, **p) for p in f1["participants"]])
    for u in f1["utterances"]:
        total += 1
        res = resolver1.resolve(
            RawUtterance(
                start_ms=u["start_ms"],
                end_ms=u["end_ms"],
                text=u["text"],
                platform_participant_id=u.get("platform_participant_id"),
                participant_name=u.get("participant_name"),
                has_separate_stream=u.get("has_separate_stream", False),
                is_bot=u.get("is_bot", False),
            )
        )
        if u["expected_speaker"] == "__EXCLUDED__":
            assert res.excluded is True
            correct += 1
        else:
            assert res.speaker_name == u["expected_speaker"]
            assert res.speaker_source == SpeakerSource.PARTICIPANT_STREAM
            assert 0.9 <= res.speaker_confidence <= 1.0
            correct += 1

    # 2. Mixed stream + active speaker timeline
    f2 = FIXTURES["mixed_stream_active_speaker"]
    resolver2 = SpeakerResolver(
        participants=[ParticipantRecord(id=None, **p) for p in f2["participants"]],
        active_windows=[ActiveSpeakerWindow(**w) for w in f2["active_windows"]],
    )
    for u in f2["utterances"]:
        total += 1
        res = resolver2.resolve(
            RawUtterance(start_ms=u["start_ms"], end_ms=u["end_ms"], text=u["text"])
        )
        assert res.speaker_name == u["expected_speaker"]
        assert res.speaker_source == SpeakerSource.ACTIVE_SPEAKER
        assert 0.45 <= res.speaker_confidence <= 0.90
        correct += 1

    # 3. Shared device with machine diarization labels + co-occurrence voting
    f3 = FIXTURES["shared_device_machine_labels"]
    utts3 = [
        RawUtterance(
            start_ms=u["start_ms"],
            end_ms=u["end_ms"],
            text=u["text"],
            diarization_label=u["diarization_label"],
        )
        for u in f3["utterances"]
    ]
    resolver3 = SpeakerResolver(
        participants=[ParticipantRecord(id=None, **p) for p in f3["participants"]],
        active_windows=[ActiveSpeakerWindow(**w) for w in f3["active_windows"]],
        utterances_for_voting=utts3,
    )
    for u, raw in zip(f3["utterances"], utts3, strict=True):
        total += 1
        res = resolver3.resolve(raw)
        assert res.speaker_name == u["expected_speaker"]
        assert res.speaker_source == SpeakerSource.MACHINE_DIARIZATION
        correct += 1

    # 4. Rejoining participant + duplicate display names
    f4 = FIXTURES["rejoining_and_duplicates"]
    resolver4 = SpeakerResolver([ParticipantRecord(id=None, **p) for p in f4["participants"]])
    for u in f4["utterances"]:
        total += 1
        res = resolver4.resolve(
            RawUtterance(
                start_ms=u["start_ms"],
                end_ms=u["end_ms"],
                text=u["text"],
                platform_participant_id=u["platform_participant_id"],
                participant_name=u["participant_name"],
                has_separate_stream=u["has_separate_stream"],
            )
        )
        assert res.speaker_name == u["expected_speaker"]
        correct += 1

    accuracy = (correct / total) * 100.0
    print(
        f"\n[Phase 4 Fixture Report] Speaker Attribution Accuracy: {correct}/{total} ({accuracy:.1f}%)"
    )
    assert accuracy == 100.0


def test_overlap_detection_backchannel_and_turns() -> None:
    """Verify sweep-line overlap grouping, classification, backchannel re-join, and turn stats."""
    raw_segs = FIXTURES["heavy_interruptions_and_backchannels"]["segments"]
    seg_likes = [
        SegmentLike(
            id=uuid.uuid4(),
            speaker_name=s["speaker_name"],
            participant_id=None,
            start_ms=s["start_ms"],
            end_ms=s["end_ms"],
            text=s["text"],
        )
        for s in raw_segs
    ]

    cleaned, groups = detect_and_resolve_overlaps(seg_likes, threshold_ms=300)
    group_types = [g.overlap_type for g in groups]

    print(
        f"[Phase 4 Overlap Report] Overlap groups found: {len(groups)} "
        f"(types={group_types}), cleaned segments: {len(cleaned)}"
    )

    assert len(groups) == 3
    assert set(group_types) == {"backchannel", "interruption", "crosstalk"}

    # Backchannel "yeah" must NOT break Anchal's sentence into two turns
    anchal_first = next(s for s in cleaned if s.speaker_name == "Anchal Keshri")
    assert "deploy the hybrid retriever tonight." in anchal_first.text
    assert len(anchal_first.backchannels) == 1
    assert anchal_first.backchannels[0]["text"] == "yeah"

    # Turn merging & stats
    turn_inputs = [
        TurnInput(
            id=s.id,
            participant_id=None,
            speaker_name=s.speaker_name,
            speaker_source=SpeakerSource.PARTICIPANT_STREAM,
            speaker_confidence=0.95,
            start_ms=s.start_ms,
            end_ms=s.end_ms,
            text=s.text,
            is_overlap=s.is_overlap,
            overlap_group_id=s.overlap_group_id,
        )
        for s in cleaned
    ]
    turns = merge_segments_into_turns(turn_inputs)
    stats = compute_meeting_stats(turn_inputs, groups, turns)
    assert stats["overlap_summary"]["total_groups"] == 3
    assert stats["overlap_summary"]["backchannels"] == 1
    assert stats["overlap_summary"]["interruptions"] == 1
    assert stats["overlap_summary"]["crosstalk"] == 1
    assert sum(s["speaking_share_pct"] for s in stats["speakers"]) == pytest.approx(100.0, abs=0.5)


@pytest.mark.skipif(not _db_available(), reason="PostgreSQL is not reachable.")
def test_ingestion_partial_to_final_out_of_order_and_api() -> None:
    """Verify partial->final upsert, duplicate safety, overlap reconciliation, and transcript API."""
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]

    with SessionLocal() as db:
        user = create_user(
            db,
            UserCreate(
                email=f"p4-{suffix}@vinxa.ai",
                password_hash="hash",
                name="Phase4 Tester",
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
                title="Phase 4 Overlap Integration",
                platform=MeetingPlatform.MEET,
                meeting_url="https://meet.google.com/p4-test",
                status=MeetingStatus.IN_CALL,
            ),
        )

        # Partial -> final revision on same provider_seq=101 (no duplicate!)
        ingest_realtime_utterance(
            db,
            meeting,
            {
                "provider_seq": 101,
                "participant": {"id": "p1", "name": "Anchal Keshri"},
                "words": [
                    {
                        "text": "Let's",
                        "start_timestamp": {"relative": 1.0},
                        "end_timestamp": {"relative": 1.4},
                    },
                    {
                        "text": "check",
                        "start_timestamp": {"relative": 1.4},
                        "end_timestamp": {"relative": 1.8},
                    },
                ],
            },
            is_final=False,
        )
        ingest_realtime_utterance(
            db,
            meeting,
            {
                "provider_seq": 101,
                "participant": {"id": "p1", "name": "Anchal Keshri"},
                "words": [
                    {
                        "text": "Let's",
                        "start_timestamp": {"relative": 1.0},
                        "end_timestamp": {"relative": 1.4},
                    },
                    {
                        "text": "check",
                        "start_timestamp": {"relative": 1.4},
                        "end_timestamp": {"relative": 1.8},
                    },
                    {
                        "text": "latency.",
                        "start_timestamp": {"relative": 1.8},
                        "end_timestamp": {"relative": 2.8},
                    },
                ],
            },
            is_final=True,
        )
        # Stale out-of-order partial for seq=101 must NOT overwrite final
        ingest_realtime_utterance(
            db,
            meeting,
            {
                "provider_seq": 101,
                "participant": {"id": "p1", "name": "Anchal Keshri"},
                "words": [
                    {
                        "text": "Let's",
                        "start_timestamp": {"relative": 1.0},
                        "end_timestamp": {"relative": 1.4},
                    },
                ],
            },
            is_final=False,
        )
        # Overlapping speaker B
        ingest_realtime_utterance(
            db,
            meeting,
            {
                "provider_seq": 102,
                "participant": {"id": "p2", "name": "Rohan Verma"},
                "words": [
                    {
                        "text": "Latency",
                        "start_timestamp": {"relative": 2.0},
                        "end_timestamp": {"relative": 2.5},
                    },
                    {
                        "text": "is",
                        "start_timestamp": {"relative": 2.5},
                        "end_timestamp": {"relative": 2.7},
                    },
                    {
                        "text": "90ms.",
                        "start_timestamp": {"relative": 2.7},
                        "end_timestamp": {"relative": 3.4},
                    },
                ],
            },
            is_final=True,
        )

        segs = list(
            db.scalars(
                select(TranscriptSegment)
                .where(TranscriptSegment.meeting_id == meeting.id)
                .order_by(TranscriptSegment.start_ms.asc())
            ).all()
        )
        assert len(segs) == 2
        assert segs[0].text == "Let's check latency."
        assert segs[0].is_final is True

        stats = reconcile_and_finalize_transcript(db, meeting)
        assert stats["overlap_summary"]["total_groups"] == 1

        groups = list(
            db.scalars(select(OverlapGroup).where(OverlapGroup.meeting_id == meeting.id)).all()
        )
        assert len(groups) == 1

        # Verify API endpoints
        tr_resp = client.get(
            f"/api/meetings/{meeting.id}/transcript?mode=segments&include_overlap=true"
        )
        assert tr_resp.status_code == 200
        tr_data = tr_resp.json()
        assert tr_data["total"] == 2
        assert tr_data["items"][0]["is_overlap"] is True

        st_resp = client.get(f"/api/meetings/{meeting.id}/stats")
        assert st_resp.status_code == 200
        assert st_resp.json()["stats"]["overlap_summary"]["total_groups"] == 1

        delete_meeting(db, meeting)
        db.delete(user)
        db.commit()
