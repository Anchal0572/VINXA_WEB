from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clients.recall import get_recall_client
from app.core.logging import get_logger
from app.core.security import get_current_user
from app.db.session import SessionLocal, get_db
from app.models.enums import MeetingPlatform, MeetingStatus, SpeakerSource
from app.models.intelligence import Summary
from app.models.meeting import OverlapGroup, TranscriptSegment
from app.models.user import User
from app.schemas.insights import SummaryRead
from app.schemas.meeting import MeetingCreate, MeetingRead, MeetingUpdate
from app.schemas.recall import CreateMeetingRequest
from app.schemas.transcript import (
    MeetingStatsResponse,
    TranscriptItem,
    TranscriptPageResponse,
)
from app.services.crud import (
    create_meeting,
    delete_meeting,
    get_meeting_for_user,
    list_meetings_for_user,
    update_meeting,
)
from app.services.insights import generate_meeting_insights
from app.services.transcript.ingestion import reconcile_and_finalize_transcript
from app.services.transcript.turns import TurnInput, merge_segments_into_turns
from app.utils.meeting_url import detect_platform_and_validate_url

router = APIRouter(prefix="/api/meetings", tags=["meetings"])
logger = get_logger(__name__)


@router.post("", response_model=MeetingRead, status_code=status.HTTP_201_CREATED)
async def create_meeting_endpoint(
    payload: CreateMeetingRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MeetingRead:
    """Validate meeting URL, create Meeting record, and dispatch a Recall bot."""
    try:
        platform = detect_platform_and_validate_url(payload.meeting_url)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    owner_id = current_user.id
    title = (payload.title or f"{platform.value.title()} Meeting").strip()[:500]

    meeting = create_meeting(
        db,
        MeetingCreate(
            owner_id=owner_id,
            title=title,
            platform=platform,
            meeting_url=payload.meeting_url.strip(),
            status=MeetingStatus.SCHEDULED if payload.join_at else MeetingStatus.JOINING,
            language=payload.language,
            pii_redaction_enabled=payload.pii_redaction_enabled,
            pii_keep_original=payload.pii_keep_original,
        ),
    )

    recall = get_recall_client()
    try:
        bot_id = await recall.create_bot(
            meeting_url=meeting.meeting_url,
            join_at=payload.join_at.isoformat() if payload.join_at else None,
            language=payload.language,
        )
    except Exception as exc:
        logger.exception("Failed to create Recall bot for meeting_id=%s: %s", meeting.id, exc)
        update_meeting(db, meeting, MeetingUpdate(status=MeetingStatus.FAILED))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to dispatch meeting bot to Recall.ai. Use 'Replay Demo Meeting' to test with sample data.",
        ) from exc

    updated = update_meeting(db, meeting, MeetingUpdate(recall_bot_id=bot_id))
    return MeetingRead.model_validate(updated)


@router.post("/replay-demo", response_model=MeetingRead, status_code=status.HTTP_201_CREATED)
async def replay_demo_meeting_endpoint(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MeetingRead:
    """Create a demo meeting and replay the heavy-overlap sample through the real webhook pipeline."""
    from app.clients.recall import MockRecallClient

    bot_id = f"mock-bot-{uuid.uuid4().hex[:12]}"
    meeting = create_meeting(
        db,
        MeetingCreate(
            owner_id=current_user.id,
            title="Heavy-Overlap Demo Replay",
            platform=MeetingPlatform.MEET,
            meeting_url="https://meet.google.com/demo-overlap-replay",
            recall_bot_id=bot_id,
            status=MeetingStatus.JOINING,
            language="en",
        ),
    )
    import os

    mock_recall = MockRecallClient()
    local_port = os.getenv("PORT", "8000")
    asyncio.create_task(
        mock_recall.replay_sample_events(
            bot_id,
            "mock_meeting_overlap.json",
            delay_sec=0.35,
            base_url=f"http://127.0.0.1:{local_port}",
        )
    )
    return MeetingRead.model_validate(meeting)


@router.get("", response_model=list[MeetingRead])
def list_meetings_endpoint(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[MeetingRead]:
    """List recent meetings owned by the current user with pagination."""
    return [
        MeetingRead.model_validate(m)
        for m in list_meetings_for_user(db, current_user.id, limit=limit, offset=offset)
    ]


@router.get("/{meeting_id}", response_model=MeetingRead)
def get_meeting_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MeetingRead:
    """Get a single meeting owned by the current user."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")
    return MeetingRead.model_validate(meeting)


@router.delete("/{meeting_id}", status_code=status.HTTP_200_OK)
def delete_meeting_data_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Delete a meeting owned by the current user and all associated data."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")
    delete_meeting(db, meeting)
    return {"status": "deleted", "meeting_id": str(meeting_id)}


@router.post("/{meeting_id}/leave", status_code=status.HTTP_202_ACCEPTED)
async def leave_meeting_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Instruct the Recall bot to leave the active meeting."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")
    if not meeting.recall_bot_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Meeting does not have an active bot ID.",
        )

    recall = get_recall_client()
    await recall.leave_call(meeting.recall_bot_id)
    return {"status": "leaving", "bot_id": meeting.recall_bot_id}


@router.get("/{meeting_id}/transcript", response_model=TranscriptPageResponse)
def get_meeting_transcript_endpoint(
    meeting_id: uuid.UUID,
    mode: str = Query(default="turns", pattern="^(turns|segments)$"),
    include_overlap: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TranscriptPageResponse:
    """Return paginated meeting transcript in either 'turns' or 'segments' mode."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")

    stmt = (
        select(TranscriptSegment)
        .where(TranscriptSegment.meeting_id == meeting_id)
        .order_by(TranscriptSegment.start_ms.asc(), TranscriptSegment.end_ms.asc())
    )
    if not include_overlap:
        stmt = stmt.where(TranscriptSegment.is_overlap.is_(False))

    segments = list(db.scalars(stmt).all())
    groups = list(
        db.scalars(
            select(OverlapGroup)
            .where(OverlapGroup.meeting_id == meeting_id)
            .order_by(OverlapGroup.start_ms.asc())
        ).all()
    )
    group_type_by_id = {g.id: g.overlap_type for g in groups}

    if mode == "segments":
        all_items = [
            TranscriptItem(
                id=s.id,
                segment_ids=[s.id],
                speaker_name=s.speaker_name,
                speaker_source=s.speaker_source,
                speaker_confidence=s.speaker_confidence,
                start_ms=s.start_ms,
                end_ms=s.end_ms,
                text=s.text,
                is_overlap=s.is_overlap,
                overlap_group_id=s.overlap_group_id,
                overlap_type=(
                    group_type_by_id.get(s.overlap_group_id) if s.overlap_group_id else None
                ),
                is_final=s.is_final,
            )
            for s in segments
        ]
    else:
        turns = merge_segments_into_turns(
            [
                TurnInput(
                    id=s.id,
                    participant_id=s.participant_id,
                    speaker_name=s.speaker_name,
                    speaker_source=s.speaker_source or SpeakerSource.UNKNOWN,
                    speaker_confidence=s.speaker_confidence,
                    start_ms=s.start_ms,
                    end_ms=s.end_ms,
                    text=s.text,
                    is_overlap=s.is_overlap,
                    overlap_group_id=s.overlap_group_id,
                )
                for s in segments
            ]
        )
        all_items = [
            TranscriptItem(
                id=t.segment_ids[0] if t.segment_ids else None,
                segment_ids=t.segment_ids,
                speaker_name=t.speaker_name,
                speaker_source=t.speaker_source,
                speaker_confidence=t.speaker_confidence,
                start_ms=t.start_ms,
                end_ms=t.end_ms,
                text=t.text,
                is_overlap=t.is_overlap,
                overlap_group_id=t.overlap_group_id,
                overlap_type=(
                    group_type_by_id.get(t.overlap_group_id) if t.overlap_group_id else None
                ),
                is_final=True,
            )
            for t in turns
        ]

    total = len(all_items)
    paged = all_items[offset : offset + limit]
    return TranscriptPageResponse(
        meeting_id=meeting_id,
        mode=mode,
        total=total,
        limit=limit,
        offset=offset,
        items=paged,
        overlap_groups=[
            {
                "id": str(g.id),
                "start_ms": g.start_ms,
                "end_ms": g.end_ms,
                "overlap_type": g.overlap_type,
                "participant_ids": [str(pid) for pid in g.participant_ids],
            }
            for g in groups
        ],
    )


@router.get("/{meeting_id}/stats", response_model=MeetingStatsResponse)
def get_meeting_stats_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MeetingStatsResponse:
    """Return speaker talk-time, interruption counts, and overlap stats for a meeting."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")

    stats = meeting.meeting_stats
    if stats is None:
        stats = reconcile_and_finalize_transcript(db, meeting)

    return MeetingStatsResponse(meeting_id=meeting_id, stats=stats)


@router.get("/{meeting_id}/live")
async def stream_live_transcript_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Server-Sent Events stream of new transcript segments while the meeting is in progress."""
    with SessionLocal() as db:
        meeting = get_meeting_for_user(db, meeting_id, current_user.id)
        if meeting is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")

    owner_id = current_user.id

    async def event_generator() -> AsyncGenerator[str, None]:
        seen_versions: dict[uuid.UUID, tuple[str, bool]] = {}
        for _ in range(120):
            with SessionLocal() as db:
                current_meeting = get_meeting_for_user(db, meeting_id, owner_id)
                if current_meeting is None:
                    yield 'event: error\ndata: {"detail": "Meeting not found"}\n\n'
                    return

                segments = list(
                    db.scalars(
                        select(TranscriptSegment)
                        .where(TranscriptSegment.meeting_id == meeting_id)
                        .order_by(TranscriptSegment.start_ms.asc())
                    ).all()
                )
                for seg in segments:
                    sig = (seg.text, seg.is_final)
                    if seen_versions.get(seg.id) != sig:
                        seen_versions[seg.id] = sig
                        payload = {
                            "id": str(seg.id),
                            "speaker_name": seg.speaker_name,
                            "speaker_source": seg.speaker_source.value,
                            "speaker_confidence": seg.speaker_confidence,
                            "start_ms": seg.start_ms,
                            "end_ms": seg.end_ms,
                            "text": seg.text,
                            "is_final": seg.is_final,
                            "is_overlap": seg.is_overlap,
                        }
                        yield f"event: segment\ndata: {json.dumps(payload)}\n\n"

                if current_meeting.status in {MeetingStatus.COMPLETED, MeetingStatus.FAILED}:
                    yield (
                        f"event: done\ndata: "
                        f"{json.dumps({'status': current_meeting.status.value})}\n\n"
                    )
                    return

            await asyncio.sleep(0.5)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.get("/{meeting_id}/summary", response_model=SummaryRead)
def get_meeting_summary_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SummaryRead:
    """Return the AI-generated structured summary for a user's meeting."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")

    summary = db.scalar(select(Summary).where(Summary.meeting_id == meeting_id))
    if summary is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Summary has not been generated yet.",
        )
    return SummaryRead.model_validate(summary)


@router.post("/{meeting_id}/regenerate-summary", response_model=SummaryRead)
async def regenerate_meeting_summary_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SummaryRead:
    """Regenerate structured summary and action items for a user's meeting."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")

    summary, _ = await generate_meeting_insights(db, meeting)
    return SummaryRead.model_validate(summary)


@router.patch("/{meeting_id}/settings", response_model=MeetingRead)
def update_meeting_settings_endpoint(
    meeting_id: uuid.UUID,
    payload: MeetingUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MeetingRead:
    """Update per-meeting language or PII redaction preferences."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")
    updated = update_meeting(db, meeting, payload)
    return MeetingRead.model_validate(updated)
