from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intelligence import ActionItem, Summary
from app.models.meeting import Meeting, OverlapGroup, TranscriptSegment


def compute_meeting_health_score(db: Session, meeting: Meeting) -> dict[str, Any]:
    """Compute a 0-100 meeting health score from balance, decisions, actions, and overlaps."""
    stats = meeting.meeting_stats or {}
    speakers = list(stats.get("speakers", []))

    # 1. Participation balance (0-35 pts): 100% - max_share deviation from equal share
    if len(speakers) <= 1:
        balance_score = 20.0 if len(speakers) == 1 else 0.0
    else:
        ideal_pct = 100.0 / len(speakers)
        max_dev = max(abs(float(s.get("speaking_share_pct", 0.0)) - ideal_pct) for s in speakers)
        balance_score = max(0.0, 35.0 * (1.0 - min(1.0, max_dev / 60.0)))

    # 2. Decisions made (0-25 pts)
    summary = db.scalar(select(Summary).where(Summary.meeting_id == meeting.id))
    decisions_count = len(summary.decisions or []) if summary else 0
    decisions_score = min(25.0, decisions_count * 12.5)

    # 3. Action items assigned (0-25 pts)
    actions_count = len(
        list(db.scalars(select(ActionItem.id).where(ActionItem.meeting_id == meeting.id)).all())
    )
    actions_score = min(25.0, actions_count * 12.5)

    # 4. Low overlap ratio (0-15 pts)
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
    overlap_score = max(0.0, 15.0 * (1.0 - min(1.0, ov_ratio * 2.0)))

    total = round(balance_score + decisions_score + actions_score + overlap_score, 1)
    return {
        "meeting_id": str(meeting.id),
        "health_score": total,
        "breakdown": {
            "participation_balance": round(balance_score, 1),
            "decisions_score": round(decisions_score, 1),
            "action_items_score": round(actions_score, 1),
            "overlap_score": round(overlap_score, 1),
        },
    }


def compute_cross_meeting_analytics(
    db: Session,
    owner_id: object | None = None,
) -> dict[str, Any]:
    """Aggregate talk-time, interruptions, and dominance across completed meetings."""
    stmt = select(Meeting)
    if owner_id is not None:
        stmt = stmt.where(Meeting.owner_id == owner_id)
    meetings = list(db.scalars(stmt).all())
    talk_sec: dict[str, float] = defaultdict(float)
    interruptions_initiated: dict[str, int] = defaultdict(int)
    times_interrupted: dict[str, int] = defaultdict(int)
    meetings_count: dict[str, int] = defaultdict(int)

    for m in meetings:
        stats = m.meeting_stats or {}
        for sp in stats.get("speakers", []):
            name = str(sp.get("speaker_name", ""))
            if not name:
                continue
            talk_sec[name] += float(sp.get("talk_time_sec", 0.0))
            interruptions_initiated[name] += int(sp.get("interruptions_initiated", 0))
            meetings_count[name] += 1

        # Count who gets interrupted most from overlap_groups
        groups = list(
            db.scalars(select(OverlapGroup).where(OverlapGroup.meeting_id == m.id)).all()
        )
        for g in groups:
            if g.overlap_type != "interruption":
                continue
            segs = list(
                db.scalars(
                    select(TranscriptSegment)
                    .where(TranscriptSegment.overlap_group_id == g.id)
                    .order_by(TranscriptSegment.start_ms.asc())
                ).all()
            )
            if len(segs) >= 2:
                times_interrupted[segs[0].speaker_name] += 1

    speakers_summary = [
        {
            "speaker_name": name,
            "total_talk_time_sec": round(talk_sec[name], 2),
            "meetings_attended": meetings_count[name],
            "interruptions_initiated": interruptions_initiated[name],
            "times_interrupted": times_interrupted[name],
        }
        for name in sorted(talk_sec.keys(), key=lambda k: -talk_sec[k])
    ]

    dominant = speakers_summary[0]["speaker_name"] if speakers_summary else None
    most_interrupted = (
        max(times_interrupted.items(), key=lambda x: x[1])[0] if times_interrupted else None
    )

    return {
        "meetings_analyzed": len(meetings),
        "dominant_speaker": dominant,
        "most_interrupted_speaker": most_interrupted,
        "speakers": speakers_summary,
    }
