from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import ActionItemStatus, MeetingStatus
from app.models.intelligence import ActionItem, Summary
from app.models.meeting import Meeting, Participant


def generate_meeting_prep_brief(db: Session, meeting: Meeting) -> dict[str, Any]:
    """Generate a pre-meeting brief from prior meetings sharing title or participants."""
    cur_participants = list(
        db.scalars(select(Participant).where(Participant.meeting_id == meeting.id)).all()
    )
    cur_emails = {p.email.lower() for p in cur_participants if p.email}
    cur_names = {p.display_name.lower() for p in cur_participants}
    title_words = {w.lower() for w in meeting.title.split() if len(w) >= 4}

    prior_meetings = list(
        db.scalars(
            select(Meeting)
            .where(
                Meeting.id != meeting.id,
                Meeting.owner_id == meeting.owner_id,
                Meeting.status == MeetingStatus.COMPLETED,
                Meeting.created_at <= meeting.created_at,
            )
            .order_by(Meeting.created_at.desc())
            .limit(20)
        ).all()
    )

    related: list[Meeting] = []
    for pm in prior_meetings:
        pm_words = {w.lower() for w in pm.title.split() if len(w) >= 4}
        if title_words & pm_words:
            related.append(pm)
            continue
        pm_parts = list(
            db.scalars(select(Participant).where(Participant.meeting_id == pm.id)).all()
        )
        pm_emails = {p.email.lower() for p in pm_parts if p.email}
        pm_names = {p.display_name.lower() for p in pm_parts}
        if (cur_emails & pm_emails) or (cur_names & pm_names):
            related.append(pm)

    related = related[:5]
    related_ids = [m.id for m in related]

    open_items = (
        list(
            db.scalars(
                select(ActionItem).where(
                    ActionItem.meeting_id.in_(related_ids),
                    ActionItem.status == ActionItemStatus.OPEN,
                )
            ).all()
        )
        if related_ids
        else []
    )

    summaries = (
        list(db.scalars(select(Summary).where(Summary.meeting_id.in_(related_ids))).all())
        if related_ids
        else []
    )

    last_decisions: list[dict[str, Any]] = []
    unresolved_questions: list[str] = []
    for s in summaries:
        for d in list(s.decisions or [])[:3]:
            last_decisions.append(d)
        detailed = s.detailed or {}
        if isinstance(detailed, dict):
            for q in detailed.get("open_questions", []):
                unresolved_questions.append(str(q))

    return {
        "meeting_id": str(meeting.id),
        "meeting_title": meeting.title,
        "related_meetings": [
            {"id": str(m.id), "title": m.title, "created_at": m.created_at.isoformat()}
            for m in related
        ],
        "open_action_items": [
            {
                "id": str(ai.id),
                "owner_name": ai.owner_name,
                "description": ai.description,
                "due_date": str(ai.due_date) if ai.due_date else None,
            }
            for ai in open_items
        ],
        "last_decisions": last_decisions[:6],
        "unresolved_questions": unresolved_questions[:6],
    }
