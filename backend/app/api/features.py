from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.session import get_db
from app.models.meeting import TranscriptSegment
from app.models.user import User
from app.services.analytics import compute_cross_meeting_analytics
from app.services.crud import get_meeting_for_user
from app.services.health_score import compute_detailed_health_score
from app.services.messaging_bot import (
    create_integration_link_code,
    handle_incoming_bot_message,
)
from app.services.multilingual import detect_text_language
from app.services.prep_brief import generate_meeting_prep_brief
from app.services.reminders import send_due_action_item_reminders
from app.services.sharing import create_meeting_share, fetch_shared_meeting
from app.services.soundbites import create_soundbite, get_soundbite_by_token

router = APIRouter(tags=["differentiators"])


class SoundbiteCreateRequest(BaseModel):
    """Request to create a shareable soundbite clip."""

    start_ms: int
    end_ms: int
    title: str | None = None


class ShareCreateRequest(BaseModel):
    """Request to create a read-only meeting share link."""

    password: str | None = None


class ShareAccessRequest(BaseModel):
    """Optional password when accessing a shared meeting link."""

    password: str | None = None


class LinkCodeRequest(BaseModel):
    """Request to generate a one-time Telegram/Slack link code."""

    provider: str = "telegram"


@router.get("/api/analytics/overview")
def cross_meeting_analytics_endpoint(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return cross-meeting talk-time, interruption, and dominance analytics for current user."""
    return compute_cross_meeting_analytics(db, owner_id=current_user.id)


@router.get("/api/meetings/{meeting_id}/health-score")
def meeting_health_score_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return 0-100 health score for a user's meeting."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")
    return compute_detailed_health_score(db, meeting)


@router.get("/api/meetings/{meeting_id}/prep-brief")
def meeting_prep_brief_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Generate a pre-meeting prep brief from prior related meetings of the current user."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")
    return generate_meeting_prep_brief(db, meeting)


@router.post("/api/meetings/{meeting_id}/soundbites", status_code=status.HTTP_201_CREATED)
def create_soundbite_endpoint(
    meeting_id: uuid.UUID,
    payload: SoundbiteCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Create a shareable soundbite clip for a user's meeting."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")
    clip = create_soundbite(
        db, meeting, start_ms=payload.start_ms, end_ms=payload.end_ms, title=payload.title
    )
    return {
        "id": str(clip.id),
        "share_token": clip.share_token,
        "title": clip.title,
        "start_ms": clip.start_ms,
        "end_ms": clip.end_ms,
        "speaker_names": clip.speaker_names,
        "text": clip.text,
        "audio_url": clip.audio_url,
    }


@router.get("/api/meetings/{meeting_id}/soundbites")
def list_soundbites_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """List saved highlight soundbites for a meeting."""
    from app.models.features import Soundbite

    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")
    clips = list(
        db.scalars(
            select(Soundbite)
            .where(Soundbite.meeting_id == meeting_id)
            .order_by(Soundbite.start_ms.asc())
        ).all()
    )
    return [
        {
            "id": str(c.id),
            "meeting_id": str(c.meeting_id),
            "share_token": c.share_token,
            "title": c.title,
            "start_ms": c.start_ms,
            "end_ms": c.end_ms,
            "speaker_names": c.speaker_names,
            "text": c.text,
        }
        for c in clips
    ]


@router.get("/api/soundbites/{share_token}")
def get_soundbite_endpoint(
    share_token: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Public read-only endpoint for a shared soundbite clip."""
    clip = get_soundbite_by_token(db, share_token)
    if clip is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Soundbite not found.")
    return {
        "id": str(clip.id),
        "meeting_id": str(clip.meeting_id),
        "title": clip.title,
        "start_ms": clip.start_ms,
        "end_ms": clip.end_ms,
        "speaker_names": clip.speaker_names,
        "text": clip.text,
        "audio_url": clip.audio_url,
    }


@router.post("/api/meetings/{meeting_id}/share", status_code=status.HTTP_201_CREATED)
def create_meeting_share_endpoint(
    meeting_id: uuid.UUID,
    payload: ShareCreateRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Create a read-only shareable meeting link with optional password."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")
    share = create_meeting_share(db, meeting, password=payload.password if payload else None)
    return {
        "id": str(share.id),
        "share_token": share.share_token,
        "password_protected": share.password_hash is not None,
    }


@router.post("/api/share/{share_token}")
def access_shared_meeting_endpoint(
    share_token: str,
    payload: ShareAccessRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Access a read-only shared meeting (verifying optional password)."""
    try:
        meeting, summary, segments = fetch_shared_meeting(
            db, share_token, password=payload.password if payload else None
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    from app.models.intelligence import ActionItem

    action_items = list(
        db.scalars(select(ActionItem).where(ActionItem.meeting_id == meeting.id)).all()
    )
    return {
        "meeting": {
            "id": str(meeting.id),
            "title": meeting.title,
            "platform": meeting.platform.value,
            "created_at": meeting.created_at.isoformat(),
            "health": meeting.health,
        },
        "summary": (
            {
                "tldr": summary.tldr,
                "decisions": summary.decisions or [],
                "unanswered_questions": (
                    summary.detailed.get("unanswered_questions", [])
                    if isinstance(summary.detailed, dict)
                    else []
                ),
            }
            if summary
            else None
        ),
        "action_items": [
            {
                "id": str(ai.id),
                "owner_name": ai.owner_name,
                "description": ai.description,
                "due_date": ai.due_date.isoformat() if ai.due_date else None,
                "priority": ai.priority,
                "status": ai.status.value,
            }
            for ai in action_items
        ],
        "segments": [
            {
                "speaker_name": s.speaker_name,
                "start_ms": s.start_ms,
                "end_ms": s.end_ms,
                "text": s.text,
            }
            for s in segments
        ],
    }


@router.post("/api/integrations/link-code", status_code=status.HTTP_201_CREATED)
def create_link_code_endpoint(
    payload: LinkCodeRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Generate a one-time linking code for Telegram or Slack."""
    provider = payload.provider if payload else "telegram"
    row = create_integration_link_code(db, current_user.id, provider=provider)
    return {"provider": row.provider, "link_code": row.link_code}


@router.post("/api/webhooks/telegram")
async def telegram_webhook_endpoint(
    update: dict[str, Any],
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Receive Telegram bot updates for account linking and meeting Q&A."""
    message = update.get("message") or {}
    chat_id = str((message.get("chat") or {}).get("id") or "")
    text = str(message.get("text") or "").strip()
    if not chat_id or not text:
        return {"status": "ignored"}

    reply = await handle_incoming_bot_message(db, "telegram", chat_id, text)
    return {"status": "ok", "reply": reply}


@router.post("/api/reminders/run")
async def run_reminders_endpoint(db: Session = Depends(get_db)) -> dict[str, int]:
    """Manually trigger due-date reminders for action items."""
    count = await send_due_action_item_reminders(db)
    return {"reminded_count": count}


@router.post("/api/meetings/{meeting_id}/detect-language")
def detect_meeting_language_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Detect English / Hindi / Hinglish language from meeting transcript."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")

    segs = list(
        db.scalars(
            select(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting_id)
        ).all()
    )
    combined = " ".join(s.text for s in segs)
    detected = detect_text_language(combined)
    meeting.language = detected
    db.commit()
    return {"meeting_id": str(meeting_id), "language": detected}


@router.get("/api/benchmark")
def get_benchmark_results_endpoint() -> dict[str, Any]:
    """Return latest evaluation benchmark metrics from eval/reports/latest.json."""
    report_path = Path(__file__).resolve().parents[2] / "eval" / "reports" / "latest.json"
    if not report_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Benchmark report not generated yet. Run: python -m eval.run --all",
        )
    return dict(json.loads(report_path.read_text(encoding="utf-8")))
