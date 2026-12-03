from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.live_assist import LiveAskRequest, LiveAskResponse, LiveCatchupResponse
from app.services.crud import get_meeting_for_user
from app.services.live_assist import answer_live_question, generate_live_catchup

router = APIRouter(prefix="/api/meetings", tags=["live-assist"])


@router.post("/{meeting_id}/catchup", response_model=LiveCatchupResponse)
async def catchup_meeting_endpoint(
    meeting_id: uuid.UUID,
    minutes: int | None = Query(default=None, ge=1, le=240),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LiveCatchupResponse:
    """Return an incremental live catch-up summary of the meeting so far."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")
    return await generate_live_catchup(
        db=db,
        meeting=meeting,
        requesting_user=current_user,
        minutes=minutes,
    )


@router.post("/{meeting_id}/live-ask", response_model=LiveAskResponse)
async def live_ask_meeting_endpoint(
    meeting_id: uuid.UUID,
    payload: LiveAskRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LiveAskResponse:
    """Answer a question mid-meeting using lazy-indexed chunks and citations."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")
    return await answer_live_question(
        db=db,
        meeting=meeting,
        question=payload.question.strip(),
    )
