from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import get_current_user
from app.db.session import SessionLocal, get_db
from app.models.enums import MeetingPlatform, MeetingStatus, SpeakerSource
from app.models.meeting import Meeting, Participant, TranscriptSegment
from app.models.user import User
from app.schemas.meeting import MeetingCreate, MeetingRead
from app.services.commitments import (
    evaluate_commitments_followup,
    extract_commitments_for_meeting,
)
from app.services.crud import create_meeting, get_meeting_for_user
from app.services.insights import generate_meeting_insights
from app.services.mailer import generate_followup_drafts
from app.services.rag.indexer import index_meeting

router = APIRouter(tags=["browser-capture"])
logger = get_logger(__name__)


class BrowserSessionCreateRequest(BaseModel):
    """Request payload to start a browser microphone / shared-tab recording session."""

    title: str = "Browser Recording"
    language: str = "auto"
    pii_redaction_enabled: bool | None = None
    speaker_name: str | None = None


def _upsert_browser_segment(
    db: Session,
    meeting_id: uuid.UUID,
    speaker_name: str,
    start_ms: int,
    end_ms: int,
    text: str,
    is_final: bool,
    provider_seq: int,
) -> TranscriptSegment:
    existing = db.scalar(
        select(TranscriptSegment).where(
            TranscriptSegment.meeting_id == meeting_id,
            TranscriptSegment.provider_seq == provider_seq,
        )
    )
    if existing is not None:
        existing.text = text
        existing.end_ms = max(existing.end_ms, end_ms)
        existing.is_final = existing.is_final or is_final
        existing.speaker_name = speaker_name
        db.commit()
        db.refresh(existing)
        return existing

    seg = TranscriptSegment(
        meeting_id=meeting_id,
        speaker_name=speaker_name,
        speaker_source=SpeakerSource.PARTICIPANT_STREAM,
        speaker_confidence=0.98,
        start_ms=max(0, start_ms),
        end_ms=max(start_ms + 200, end_ms),
        text=text,
        is_final=is_final,
        is_overlap=False,
        provider_seq=provider_seq,
    )
    db.add(seg)
    db.commit()
    db.refresh(seg)
    return seg


_FINALIZE_LOCKS: dict[uuid.UUID, asyncio.Lock] = {}


async def _finalize_browser_meeting(db: Session, meeting: Meeting) -> None:
    lock = _FINALIZE_LOCKS.setdefault(meeting.id, asyncio.Lock())
    async with lock:
        db.refresh(meeting)
        if meeting.status == MeetingStatus.COMPLETED:
            return
        meeting.status = MeetingStatus.PROCESSING
        meeting.ended_at = datetime.now(UTC)
        if meeting.started_at:
            meeting.duration_sec = max(
                1, int((meeting.ended_at - meeting.started_at).total_seconds())
            )
        db.commit()

        try:
            await generate_meeting_insights(db, meeting)
            await index_meeting(db, meeting)
            await extract_commitments_for_meeting(db, meeting)
            await evaluate_commitments_followup(db, meeting)
            await generate_followup_drafts(
                db,
                meeting,
                auto_send_after_meeting=not get_settings().MOCK_MODE,
            )
        except Exception as exc:
            logger.warning("Browser meeting post-processing warning for %s: %s", meeting.id, exc)

        meeting.status = MeetingStatus.COMPLETED
        db.commit()


@router.post(
    "/api/meetings/browser-session",
    response_model=MeetingRead,
    status_code=status.HTTP_201_CREATED,
)
def create_browser_session_endpoint(
    payload: BrowserSessionCreateRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MeetingRead:
    """Create a live meeting backed by browser microphone / shared-tab audio capture."""
    req = payload or BrowserSessionCreateRequest()
    meeting = create_meeting(
        db,
        MeetingCreate(
            owner_id=current_user.id,
            title=(req.title or "Browser Recording").strip(),
            platform=MeetingPlatform.OTHER,
            meeting_url="https://meet.google.com/browser-capture",
            recall_bot_id=f"browser-{uuid.uuid4().hex[:12]}",
            status=MeetingStatus.IN_CALL,
            language=req.language or "auto",
            pii_redaction_enabled=req.pii_redaction_enabled,
        ),
    )
    meeting.started_at = datetime.now(UTC)
    db.add(
        Participant(
            meeting_id=meeting.id,
            platform_participant_id="browser-host",
            display_name=(req.speaker_name or current_user.name or "Speaker 1").strip(),
            email=current_user.email,
            is_host=True,
        )
    )
    db.commit()
    db.refresh(meeting)
    return MeetingRead.model_validate(meeting)


@router.post("/api/meetings/{meeting_id}/browser-session/stop", response_model=MeetingRead)
async def stop_browser_session_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MeetingRead:
    """Finalize a browser recording session and trigger summary + action items."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")
    await _finalize_browser_meeting(db, meeting)
    db.refresh(meeting)
    return MeetingRead.model_validate(meeting)


@router.websocket("/ws/meetings/{meeting_id}/audio")
async def browser_audio_stream_ws(websocket: WebSocket, meeting_id: uuid.UUID) -> None:
    """Receive browser MediaRecorder audio chunks and stream live Deepgram transcripts."""
    await websocket.accept()
    settings = get_settings()
    speaker_name = websocket.query_params.get("speaker") or "Speaker 1"

    with SessionLocal() as db:
        meeting = db.get(Meeting, meeting_id)
        if meeting is None:
            await websocket.send_json({"type": "error", "message": "Meeting not found"})
            await websocket.close(code=1008)
            return
        lang = meeting.language or "auto"

    dg_lang = "multi" if lang in {"auto", "hinglish"} else lang
    use_deepgram = bool(settings.DEEPGRAM_API_KEY and not settings.MOCK_MODE)

    dg_ws: Any = None
    dg_task: asyncio.Task[None] | None = None
    chunk_counter = 0

    if use_deepgram:
        try:
            import websockets

            dg_url = (
                "wss://api.deepgram.com/v1/listen"
                f"?model=nova-2&smart_format=true&interim_results=true&diarize=true&language={dg_lang}"
            )
            dg_ws = await websockets.connect(
                dg_url,
                additional_headers={"Authorization": f"Token {settings.DEEPGRAM_API_KEY}"},
            )

            async def _read_deepgram() -> None:
                nonlocal speaker_name
                seq_map: dict[int, int] = {}
                try:
                    async for raw_msg in dg_ws:
                        data = json.loads(raw_msg)
                        channel = data.get("channel") or {}
                        alts = channel.get("alternatives") or []
                        if not alts:
                            continue
                        transcript = str(alts[0].get("transcript", "")).strip()
                        if not transcript:
                            continue
                        start_sec = float(data.get("start", 0.0) or 0.0)
                        dur_sec = float(data.get("duration", 1.0) or 1.0)
                        is_final = bool(data.get("is_final", False))
                        start_ms = int(start_sec * 1000)
                        end_ms = int((start_sec + dur_sec) * 1000)
                        bucket = start_ms // 500
                        seq = seq_map.setdefault(bucket, 100000 + bucket)

                        # Use Deepgram diarization speaker tag if multiple speakers detected
                        words = alts[0].get("words") or []
                        spk = speaker_name
                        if words and words[0].get("speaker") is not None:
                            spk_idx = int(words[0]["speaker"])
                            if spk_idx > 0:
                                spk = f"Speaker {spk_idx + 1}"

                        with SessionLocal() as db:
                            seg = _upsert_browser_segment(
                                db,
                                meeting_id=meeting_id,
                                speaker_name=spk,
                                start_ms=start_ms,
                                end_ms=end_ms,
                                text=transcript,
                                is_final=is_final,
                                provider_seq=seq,
                            )
                        await websocket.send_json(
                            {
                                "type": "transcript",
                                "id": str(seg.id),
                                "speaker_name": seg.speaker_name,
                                "start_ms": seg.start_ms,
                                "end_ms": seg.end_ms,
                                "text": seg.text,
                                "is_final": seg.is_final,
                            }
                        )
                except Exception as exc:
                    logger.debug("Deepgram WS reader ended for meeting=%s: %s", meeting_id, exc)

            dg_task = asyncio.create_task(_read_deepgram())
        except Exception as exc:
            logger.warning("Deepgram WS unavailable, falling back to local mock capture: %s", exc)
            dg_ws = None

    try:
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break

            if msg.get("bytes") is not None:
                chunk_counter += 1
                audio_bytes = msg["bytes"]
                if dg_ws is not None:
                    await dg_ws.send(audio_bytes)
                elif chunk_counter % 3 == 1:
                    # Offline / MOCK_MODE live transcription feedback
                    start_ms = (chunk_counter - 1) * 1000
                    with SessionLocal() as db:
                        seg = _upsert_browser_segment(
                            db,
                            meeting_id=meeting_id,
                            speaker_name=speaker_name,
                            start_ms=start_ms,
                            end_ms=start_ms + 1500,
                            text=f"Live browser audio captured (chunk {chunk_counter}).",
                            is_final=True,
                            provider_seq=200000 + chunk_counter,
                        )
                    await websocket.send_json(
                        {
                            "type": "transcript",
                            "id": str(seg.id),
                            "speaker_name": seg.speaker_name,
                            "start_ms": seg.start_ms,
                            "end_ms": seg.end_ms,
                            "text": seg.text,
                            "is_final": True,
                        }
                    )

            elif msg.get("text") is not None:
                try:
                    ctrl = json.loads(msg["text"])
                except Exception:
                    continue
                if ctrl.get("type") == "speaker" and ctrl.get("name"):
                    speaker_name = str(ctrl["name"]).strip()[:120]
                elif ctrl.get("type") == "stop":
                    break
    except WebSocketDisconnect:
        pass
    finally:
        if dg_ws is not None:
            with contextlib.suppress(Exception):
                await dg_ws.send(json.dumps({"type": "CloseStream"}))
                await dg_ws.close()
        if dg_task is not None:
            dg_task.cancel()

        with SessionLocal() as db:
            meeting = db.get(Meeting, meeting_id)
            if meeting is not None:
                await _finalize_browser_meeting(db, meeting)

        with contextlib.suppress(Exception):
            await websocket.send_json({"type": "completed", "meeting_id": str(meeting_id)})
            await websocket.close()
