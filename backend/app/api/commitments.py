from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.session import get_db
from app.models.enums import CommitmentStatus
from app.models.intelligence import Commitment
from app.models.meeting import Meeting
from app.models.user import User
from app.schemas.commitments import (
    CommitmentRead,
    CommitmentUpdate,
    MeetingBriefResponse,
)
from app.services.commitments import enrich_commitment_reads, get_meeting_brief
from app.services.crud import get_meeting_for_user

router = APIRouter(tags=["commitments"])


@router.get("/api/commitments", response_model=list[CommitmentRead])
def list_commitments_endpoint(
    commitment_status: CommitmentStatus | None = Query(default=None, alias="status"),
    owner: str | None = Query(default=None),
    meeting_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[CommitmentRead]:
    """List commitments scoped to the current user's meetings with filters and pagination."""
    stmt = (
        select(Commitment)
        .join(Meeting, Meeting.id == Commitment.meeting_id)
        .where(Meeting.owner_id == current_user.id)
        .order_by(Commitment.due_date.asc().nullslast(), Commitment.created_at.desc())
    )
    if commitment_status is not None:
        stmt = stmt.where(Commitment.status == commitment_status)
    if meeting_id is not None:
        stmt = stmt.where(Commitment.meeting_id == meeting_id)
    if owner is not None and owner.strip():
        if owner.strip().lower() == "me":
            stmt = stmt.where(Commitment.owner_name.ilike(f"%{current_user.name}%"))
        else:
            stmt = stmt.where(Commitment.owner_name.ilike(f"%{owner.strip()}%"))

    rows = list(db.scalars(stmt.offset(offset).limit(limit)).all())
    return enrich_commitment_reads(db, rows)


@router.patch("/api/commitments/{commitment_id}", response_model=CommitmentRead)
def update_commitment_endpoint(
    commitment_id: uuid.UUID,
    payload: CommitmentUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CommitmentRead:
    """Manually update a commitment's status (e.g., mark done)."""
    row = db.scalar(
        select(Commitment)
        .join(Meeting, Meeting.id == Commitment.meeting_id)
        .where(Commitment.id == commitment_id, Meeting.owner_id == current_user.id)
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Commitment not found.")

    row.status = payload.status
    db.commit()
    db.refresh(row)
    return enrich_commitment_reads(db, [row])[0]


@router.get("/api/meetings/{meeting_id}/brief", response_model=MeetingBriefResponse)
def get_meeting_brief_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MeetingBriefResponse:
    """Return open and overdue commitments from earlier meetings for this meeting's participants."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")
    return get_meeting_brief(db, meeting)
