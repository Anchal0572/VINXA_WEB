from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.session import get_db
from app.models.communication import EmailLog
from app.models.meeting import Meeting
from app.models.user import User
from app.schemas.email import (
    EmailDraftUpdate,
    EmailLogRead,
    EmailSendRequest,
    EmailSendSummaryResponse,
)
from app.services.crud import get_meeting_for_user
from app.services.mailer import generate_followup_drafts, send_email_logs

router = APIRouter(tags=["emails"])


@router.get("/api/meetings/{meeting_id}/emails", response_model=list[EmailLogRead])
def list_meeting_emails_endpoint(
    meeting_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[EmailLogRead]:
    """List generated email drafts and sent logs for a user's meeting."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")

    rows = list(
        db.scalars(
            select(EmailLog)
            .where(EmailLog.meeting_id == meeting_id)
            .order_by(EmailLog.created_at.asc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return [EmailLogRead.model_validate(r) for r in rows]


@router.post("/api/meetings/{meeting_id}/emails/generate", response_model=list[EmailLogRead])
async def generate_meeting_emails_endpoint(
    meeting_id: uuid.UUID,
    auto_send: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[EmailLogRead]:
    """Generate personalised follow-up email drafts for participants with emails."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")

    drafts = await generate_followup_drafts(db, meeting, auto_send_after_meeting=auto_send)
    return [EmailLogRead.model_validate(d) for d in drafts]


@router.patch("/api/emails/{email_id}", response_model=EmailLogRead)
def update_email_draft_endpoint(
    email_id: uuid.UUID,
    payload: EmailDraftUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EmailLogRead:
    """Edit an email draft belonging to the current user's meeting."""
    row = db.scalar(
        select(EmailLog)
        .join(Meeting, Meeting.id == EmailLog.meeting_id)
        .where(EmailLog.id == email_id, Meeting.owner_id == current_user.id)
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Email draft not found.")

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(row, field, value)

    db.commit()
    db.refresh(row)
    return EmailLogRead.model_validate(row)


@router.post("/api/meetings/{meeting_id}/emails/send", response_model=EmailSendSummaryResponse)
async def send_meeting_emails_endpoint(
    meeting_id: uuid.UUID,
    payload: EmailSendRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EmailSendSummaryResponse:
    """Send all or selected follow-up email drafts for a user's meeting."""
    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")

    email_ids = payload.email_ids if payload and payload.email_ids else None
    sent_count, failed_count, rows = await send_email_logs(db, meeting, email_ids=email_ids)
    return EmailSendSummaryResponse(
        sent_count=sent_count,
        failed_count=failed_count,
        emails=[EmailLogRead.model_validate(r) for r in rows],
    )


@router.get("/api/meetings/{meeting_id}/pdf")
def download_meeting_pdf_endpoint(
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> object:
    """Download a meeting's summary, action items, and full transcript as a PDF."""
    import re

    from fastapi.responses import Response

    from app.services.pdf_export import build_meeting_pdf_bytes

    meeting = get_meeting_for_user(db, meeting_id, current_user.id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found.")

    pdf_bytes = build_meeting_pdf_bytes(db, meeting)
    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", meeting.title).strip("-") or "meeting"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_slug[:48]}-summary-transcript.pdf"'
        },
    )
