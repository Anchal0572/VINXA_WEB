from __future__ import annotations

import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intelligence import ActionItem, Summary
from app.models.meeting import Meeting, OverlapGroup, TranscriptSegment


def compute_detailed_health_score(db: Session, meeting: Meeting) -> dict[str, Any]:
    """Compute a 0-100 meeting health score with 6 sub-scores and plain-language tips."""
    stats = meeting.meeting_stats or {}
    speakers = list(stats.get("speakers", []))

    # 1. Participation balance (0-20 pts) via normalized Shannon entropy
    tips: list[str] = []
    if len(speakers) <= 1:
        balance_score = 10.0 if len(speakers) == 1 else 0.0
        if len(speakers) == 1:
            tips.append(f"{speakers[0].get('speaker_name', 'One speaker')} spoke 100% of the time.")
    else:
        shares = [max(0.0, float(s.get("speaking_share_pct", 0.0)) / 100.0) for s in speakers]
        total_s = sum(shares) or 1.0
        probs = [p / total_s for p in shares if p > 0]
        entropy = -sum(p * math.log2(p) for p in probs)
        max_entropy = math.log2(len(speakers)) or 1.0
        norm_entropy = min(1.0, entropy / max_entropy)
        balance_score = round(20.0 * norm_entropy, 1)

        top_sp = max(speakers, key=lambda s: float(s.get("speaking_share_pct", 0.0)))
        top_pct = int(round(float(top_sp.get("speaking_share_pct", 0.0))))
        top_name = str(top_sp.get("speaker_name", "Top speaker"))
        if top_pct >= 60:
            tips.append(f"{top_name} spoke {top_pct}% of the time — invite quieter voices.")
        else:
            tips.append(f"Balanced participation ({top_name} led at {top_pct}%).")

    # 2. Overlap / interruption ratio (0-15 pts)
    seg_count = len(
        list(
            db.scalars(
                select(TranscriptSegment.id).where(TranscriptSegment.meeting_id == meeting.id)
            ).all()
        )
    )
    ov_count = len(
        list(
            db.scalars(
                select(OverlapGroup.id).where(OverlapGroup.meeting_id == meeting.id)
            ).all()
        )
    )
    ov_ratio = ov_count / max(1, seg_count)
    overlap_score = round(max(0.0, 15.0 * (1.0 - min(1.0, ov_ratio * 2.5))), 1)
    if ov_ratio > 0.2:
        tips.append(f"High overlap ({ov_count} overlaps) — encourage turn-taking.")

    # 3. Decisions made (0-20 pts)
    summary = db.scalar(select(Summary).where(Summary.meeting_id == meeting.id))
    decisions_count = len(summary.decisions or []) if summary else 0
    decisions_score = round(min(20.0, decisions_count * 10.0), 1)
    if decisions_count == 0:
        tips.append("No clear decisions were captured.")

    # 4. Action items with owners and dates (0-20 pts)
    action_items = list(
        db.scalars(select(ActionItem).where(ActionItem.meeting_id == meeting.id)).all()
    )
    if not action_items:
        actions_score = 0.0
        tips.append("No action items assigned yet.")
    else:
        with_owner = sum(1 for ai in action_items if ai.owner_name.strip())
        with_due = sum(1 for ai in action_items if ai.due_date is not None)
        quality_ratio = (0.6 * (with_owner / len(action_items))) + (
            0.4 * (with_due / len(action_items))
        )
        actions_score = round(20.0 * quality_ratio, 1)
        if with_due < len(action_items):
            tips.append(
                f"{len(action_items) - with_due} action item(s) are missing a due date."
            )

    # 5. Unanswered questions (0-15 pts)
    detailed = (summary.detailed or {}) if summary and isinstance(summary.detailed, dict) else {}
    unanswered = list(detailed.get("unanswered_questions", []))
    unanswered_score = round(max(0.0, 15.0 - 5.0 * len(unanswered)), 1)
    if unanswered:
        tips.append(f"{len(unanswered)} question(s) remained unanswered.")

    # 6. Meeting length vs agenda/topic coverage (0-10 pts)
    topics_count = len(summary.topics or []) if summary and isinstance(summary.topics, list) else 0
    duration_min = (meeting.duration_sec or 0) / 60.0
    if topics_count >= 2 or (duration_min <= 45 and seg_count > 0):
        agenda_score = 10.0 if topics_count >= 1 else 7.0
    elif seg_count > 0:
        agenda_score = 5.0
    else:
        agenda_score = 0.0

    total = round(
        balance_score
        + overlap_score
        + decisions_score
        + actions_score
        + unanswered_score
        + agenda_score,
        1,
    )

    health_payload: dict[str, Any] = {
        "meeting_id": str(meeting.id),
        "health_score": total,
        "breakdown": {
            "participation_balance": balance_score,
            "overlap_interruption": overlap_score,
            "decisions_made": decisions_score,
            "action_items_quality": actions_score,
            "unanswered_questions": unanswered_score,
            "length_vs_agenda": agenda_score,
        },
        "tips": tips,
    }
    meeting.health = health_payload
    db.commit()
    return health_payload
