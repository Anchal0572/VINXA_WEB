from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.communication import WebhookEvent
from app.models.enums import MeetingStatus
from app.models.meeting import Meeting, Participant
from app.schemas.meeting import MeetingUpdate, ParticipantCreate
from app.services.crud import (
    create_participant,
    get_meeting_by_recall_bot_id,
    update_meeting,
)
from app.services.transcript.ingestion import (
    ingest_realtime_utterance,
    reconcile_and_finalize_transcript,
)

logger = get_logger(__name__)

_BOT_STATUS_MAP: dict[str, MeetingStatus] = {
    "joining_call": MeetingStatus.JOINING,
    "in_waiting_room": MeetingStatus.JOINING,
    "in_call_not_recording": MeetingStatus.IN_CALL,
    "in_call_recording": MeetingStatus.IN_CALL,
    "call_ended": MeetingStatus.PROCESSING,
    "done": MeetingStatus.PROCESSING,
    "fatal": MeetingStatus.FAILED,
    "bot_kicked": MeetingStatus.FAILED,
    "bot_rejected": MeetingStatus.FAILED,
    "waiting_room_timeout": MeetingStatus.FAILED,
    "recording_permission_denied": MeetingStatus.FAILED,
    "meeting_not_started": MeetingStatus.FAILED,
}

_BOT_REJECTION_SUBCODES = {
    "bot_kicked",
    "bot_rejected",
    "waiting_room_timeout",
    "recording_permission_denied",
    "meeting_not_started",
    "call_ended_by_host",
    "removed_from_call",
}


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _extract_bot_id(payload: dict[str, Any]) -> str | None:
    data = payload.get("data", {})
    if isinstance(data, dict):
        bot = data.get("bot", {})
        if isinstance(bot, dict) and bot.get("id"):
            return str(bot["id"])
    return None


def _find_or_create_participant(
    db: Session,
    meeting: Meeting,
    platform_participant_id: str | None,
    display_name: str,
    is_host: bool = False,
) -> Participant:
    stmt = select(Participant).where(Participant.meeting_id == meeting.id)
    if platform_participant_id:
        stmt = stmt.where(Participant.platform_participant_id == platform_participant_id)
    else:
        stmt = stmt.where(Participant.display_name == display_name)

    existing = db.scalar(stmt)
    if existing is not None:
        return existing

    return create_participant(
        db,
        ParticipantCreate(
            meeting_id=meeting.id,
            platform_participant_id=platform_participant_id,
            display_name=display_name,
            is_host=is_host,
        ),
    )


def process_recall_event_payload(db: Session, event_id: str, payload: dict[str, Any]) -> None:
    """Apply a Recall.ai webhook payload to meetings, participants, and transcript segments."""
    event_type = str(payload.get("event", ""))
    bot_id = _extract_bot_id(payload)
    if not bot_id:
        logger.warning("Recall event_id=%s missing bot.id", event_id)
        return

    meeting = get_meeting_by_recall_bot_id(db, bot_id)
    if meeting is None:
        logger.warning("No meeting found for recall_bot_id=%s (event_id=%s)", bot_id, event_id)
        return

    inner_data = payload.get("data", {}).get("data", {})
    if not isinstance(inner_data, dict):
        inner_data = {}

    if event_type.startswith("bot."):
        code = str(inner_data.get("code") or event_type.removeprefix("bot."))
        sub_code = inner_data.get("sub_code")
        updated_at = _parse_iso_dt(inner_data.get("updated_at")) or datetime.now(UTC)
        new_status = _BOT_STATUS_MAP.get(code)

        update_fields: dict[str, Any] = {}
        if new_status is not None:
            update_fields["status"] = new_status
        if code in {"in_call_not_recording", "in_call_recording"} and meeting.started_at is None:
            update_fields["started_at"] = updated_at
        if code in {"call_ended", "done"}:
            if meeting.ended_at is None:
                update_fields["ended_at"] = updated_at
            if meeting.started_at is not None and meeting.duration_sec is None:
                delta = int((updated_at - meeting.started_at).total_seconds())
                update_fields["duration_sec"] = max(delta, 0)
        if (
            code == "fatal"
            or code in _BOT_REJECTION_SUBCODES
            or str(sub_code) in _BOT_REJECTION_SUBCODES
        ):
            reason = str(sub_code or code)
            raw = dict(meeting.raw_provider_payload or {})
            raw["fatal_sub_code"] = sub_code
            raw["termination_reason"] = reason
            raw["fatal_event"] = payload
            update_fields["status"] = MeetingStatus.FAILED
            update_fields["raw_provider_payload"] = raw
            stats = dict(meeting.meeting_stats or {})
            stats["termination_reason"] = reason
            meeting.meeting_stats = stats
            logger.warning("Recall bot_id=%s terminated gracefully: reason=%s", bot_id, reason)

        if update_fields:
            update_meeting(db, meeting, MeetingUpdate(**update_fields))
        if code == "done":
            reconcile_and_finalize_transcript(db, meeting)

    elif event_type in {"participant_events.join", "participant_events.leave"}:
        participant_info = inner_data.get("participant", {})
        if isinstance(participant_info, dict):
            p_id = participant_info.get("id")
            name = str(participant_info.get("name") or "Unknown Speaker")
            is_host = bool(participant_info.get("is_host", False))
            participant = _find_or_create_participant(
                db,
                meeting,
                str(p_id) if p_id is not None else None,
                name,
                is_host=is_host,
            )
            now = datetime.now(UTC)
            if event_type == "participant_events.join" and participant.joined_at is None:
                participant.joined_at = now
                db.commit()
            elif event_type == "participant_events.leave":
                participant.left_at = now
                db.commit()

    elif event_type in {"transcript.data", "transcript.partial_data"}:
        is_final = event_type == "transcript.data"
        ingest_realtime_utterance(db, meeting, inner_data, is_final=is_final)

    elif event_type in {"transcript.done", "bot.done"}:
        logger.info("Finalizing transcript & overlap analytics for meeting_id=%s", meeting.id)
        reconcile_and_finalize_transcript(db, meeting)

    webhook_row = db.scalar(select(WebhookEvent).where(WebhookEvent.event_id == event_id))
    if webhook_row is not None:
        webhook_row.processed_at = datetime.now(UTC)
        db.commit()


async def recover_partial_transcript_from_recall(
    db: Session,
    meeting: Meeting,
    recall_client: Any,
) -> int:
    """Re-fetch full transcript from Recall.ai when real-time stream may have dropped.

    Returns the number of segments upserted/recovered.
    """
    if not meeting.recall_bot_id:
        return 0

    try:
        entries = await recall_client.get_transcript(meeting.recall_bot_id)
    except Exception as exc:
        logger.warning(
            "Partial transcript recovery failed for meeting_id=%s bot_id=%s: %s",
            meeting.id,
            meeting.recall_bot_id,
            exc,
        )
        return 0

    recovered = 0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        words = entry.get("words") or []
        if not words and not entry.get("text"):
            continue
        if not words and entry.get("text"):
            # Normalize flat entry into Recall utterance shape
            entry = {
                "participant": entry.get("participant")
                or {"name": entry.get("speaker_name") or "Unknown Speaker"},
                "words": [
                    {
                        "text": str(entry["text"]),
                        "start_timestamp": {"relative": float(entry.get("start_ms", 0)) / 1000.0},
                        "end_timestamp": {"relative": float(entry.get("end_ms", 0)) / 1000.0},
                    }
                ],
            }
        ingest_realtime_utterance(db, meeting, entry, is_final=True)
        recovered += 1

    if recovered > 0:
        reconcile_and_finalize_transcript(db, meeting)
        logger.info(
            "Recovered %d transcript entries from Recall API for meeting_id=%s",
            recovered,
            meeting.id,
        )
    return recovered
