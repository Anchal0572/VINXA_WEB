from __future__ import annotations

import hashlib
import uuid
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.enums import MeetingStatus, SpeakerSource
from app.models.meeting import Meeting, OverlapGroup, Participant, TranscriptSegment
from app.services.transcript.overlap import SegmentLike, detect_and_resolve_overlaps
from app.services.transcript.speaker_resolution import (
    ActiveSpeakerWindow,
    ParticipantRecord,
    RawUtterance,
    SpeakerResolver,
    is_bot_participant,
)
from app.services.transcript.turns import (
    TurnInput,
    compute_meeting_stats,
    merge_segments_into_turns,
)

logger = get_logger(__name__)


def _derive_provider_seq(
    inner_data: dict[str, Any],
    platform_participant_id: str | None,
    start_ms: int,
) -> int:
    """Extract provider sequence or compute a deterministic 31-bit key for partial->final upsert."""
    raw_seq = inner_data.get("provider_seq") or inner_data.get("sequence") or inner_data.get("id")
    if isinstance(raw_seq, int):
        return raw_seq
    if isinstance(raw_seq, str) and raw_seq.isdigit():
        return int(raw_seq)

    # Recall partial & final events for the same utterance share participant + start_ms
    key = f"{platform_participant_id or 'anon'}:{start_ms // 500}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    return int(digest, 16) & 0x7FFFFFFF


def _load_participant_records(db: Session, meeting_id: uuid.UUID) -> list[ParticipantRecord]:
    rows = list(db.scalars(select(Participant).where(Participant.meeting_id == meeting_id)).all())
    return [
        ParticipantRecord(
            id=p.id,
            platform_participant_id=p.platform_participant_id,
            display_name=p.display_name,
            email=p.email,
            is_host=p.is_host,
        )
        for p in rows
    ]


def _find_or_create_participant(
    db: Session,
    meeting_id: uuid.UUID,
    platform_participant_id: str | None,
    display_name: str,
    is_host: bool = False,
) -> Participant:
    stmt = select(Participant).where(Participant.meeting_id == meeting_id)
    if platform_participant_id:
        stmt = stmt.where(Participant.platform_participant_id == platform_participant_id)
    else:
        stmt = stmt.where(Participant.display_name == display_name)

    existing = db.scalar(stmt)
    if existing is not None:
        return existing

    participant = Participant(
        meeting_id=meeting_id,
        platform_participant_id=platform_participant_id,
        display_name=display_name,
        is_host=is_host,
    )
    db.add(participant)
    db.commit()
    db.refresh(participant)
    return participant


def ingest_realtime_utterance(
    db: Session,
    meeting: Meeting,
    inner_data: dict[str, Any],
    is_final: bool,
) -> TranscriptSegment | None:
    """Ingest a real-time transcript chunk, revising partial utterances in-place."""
    words = inner_data.get("words", [])
    if not isinstance(words, list) or not words:
        return None

    participant_info = inner_data.get("participant", {})
    p_id = (
        str(participant_info["id"])
        if isinstance(participant_info, dict) and participant_info.get("id") is not None
        else None
    )
    raw_name = (
        str(participant_info.get("name") or "")
        if isinstance(participant_info, dict)
        else ""
    )

    if is_bot_participant(raw_name):
        return None

    start_sec = float(words[0].get("start_timestamp", {}).get("relative", 0.0))
    end_sec = float(words[-1].get("end_timestamp", {}).get("relative", start_sec))
    start_ms = int(round(start_sec * 1000))
    end_ms = max(start_ms, int(round(end_sec * 1000)))
    text = " ".join(str(w.get("text", "")).strip() for w in words).strip()
    if not text:
        return None

    from app.services.pii import encrypt_pii_text, redact_pii_text, should_redact_pii

    redact_enabled, keep_original = should_redact_pii(db, meeting)
    encrypted_orig: str | None = None
    if redact_enabled:
        if keep_original:
            encrypted_orig = encrypt_pii_text(text)
        text = redact_pii_text(text)

    if raw_name or p_id:
        _find_or_create_participant(
            db,
            meeting.id,
            p_id,
            raw_name or "Unknown Speaker",
        )

    resolver = SpeakerResolver(participants=_load_participant_records(db, meeting.id))
    resolved = resolver.resolve(
        RawUtterance(
            start_ms=start_ms,
            end_ms=end_ms,
            text=text,
            platform_participant_id=p_id,
            participant_name=raw_name or None,
            has_separate_stream=p_id is not None and bool(raw_name),
            diarization_label=(
                str(inner_data["speaker"]) if inner_data.get("speaker") is not None else None
            ),
        )
    )
    if resolved.excluded:
        return None

    provider_seq = _derive_provider_seq(inner_data, p_id, start_ms)

    existing = db.scalar(
        select(TranscriptSegment).where(
            TranscriptSegment.meeting_id == meeting.id,
            TranscriptSegment.provider_seq == provider_seq,
        )
    )

    if existing is not None:
        # Never overwrite a finalized segment with a stale partial or duplicate
        if existing.is_final and not is_final:
            return existing
        existing.participant_id = resolved.participant_id
        existing.speaker_name = resolved.speaker_name
        existing.speaker_source = resolved.speaker_source
        existing.speaker_confidence = resolved.speaker_confidence
        existing.start_ms = start_ms
        existing.end_ms = end_ms
        existing.text = text
        if encrypted_orig is not None:
            existing.encrypted_original_text = encrypted_orig
        existing.words = words
        existing.is_final = existing.is_final or is_final
        db.commit()
        db.refresh(existing)
        return existing

    segment = TranscriptSegment(
        meeting_id=meeting.id,
        participant_id=resolved.participant_id,
        speaker_name=resolved.speaker_name,
        speaker_source=resolved.speaker_source,
        speaker_confidence=resolved.speaker_confidence,
        start_ms=start_ms,
        end_ms=end_ms,
        text=text,
        encrypted_original_text=encrypted_orig,
        words=words,
        is_final=is_final,
        provider_seq=provider_seq,
    )
    db.add(segment)
    db.commit()
    db.refresh(segment)
    return segment


def reconcile_and_finalize_transcript(
    db: Session,
    meeting: Meeting,
    async_items: list[dict[str, Any]] | None = None,
    active_windows: list[ActiveSpeakerWindow] | None = None,
    overlap_threshold_ms: int = 300,
) -> dict[str, Any]:
    """Reconcile transcript segments, run overlap detection, and compute meeting_stats."""
    if async_items:
        # Replace real-time segments with authoritative async transcript from Recall
        db.execute(
            delete(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting.id)
        )
        db.commit()

        raw_utterances: list[RawUtterance] = []
        raw_words_list: list[list[dict[str, Any]]] = []
        for item in async_items:
            words = item.get("words", [])
            if not words:
                continue
            p_info = item.get("participant") or {}
            p_id = str(p_info["id"]) if p_info.get("id") is not None else None
            p_name = str(p_info.get("name") or "") or None
            if p_name or p_id:
                _find_or_create_participant(db, meeting.id, p_id, p_name or "Unknown Speaker")

            start_sec = float(words[0].get("start_timestamp", {}).get("relative", 0.0))
            end_sec = float(words[-1].get("end_timestamp", {}).get("relative", start_sec))
            text = " ".join(str(w.get("text", "")).strip() for w in words).strip()
            if not text:
                continue
            raw_utterances.append(
                RawUtterance(
                    start_ms=int(round(start_sec * 1000)),
                    end_ms=max(int(round(start_sec * 1000)), int(round(end_sec * 1000))),
                    text=text,
                    platform_participant_id=p_id,
                    participant_name=p_name,
                    has_separate_stream=p_id is not None and bool(p_name),
                    diarization_label=item.get("speaker"),
                )
            )
            raw_words_list.append(words)

        resolver = SpeakerResolver(
            participants=_load_participant_records(db, meeting.id),
            active_windows=active_windows,
            utterances_for_voting=raw_utterances,
        )
        for idx, (utt, words) in enumerate(zip(raw_utterances, raw_words_list, strict=True)):
            resolved = resolver.resolve(utt)
            if resolved.excluded:
                continue
            db.add(
                TranscriptSegment(
                    meeting_id=meeting.id,
                    participant_id=resolved.participant_id,
                    speaker_name=resolved.speaker_name,
                    speaker_source=resolved.speaker_source,
                    speaker_confidence=resolved.speaker_confidence,
                    start_ms=utt.start_ms,
                    end_ms=utt.end_ms,
                    text=utt.text,
                    words=words,
                    is_final=True,
                    provider_seq=idx + 1,
                )
            )
        db.commit()

    # Load all segments for overlap detection & turn analytics
    db_segments = list(
        db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.meeting_id == meeting.id)
            .order_by(TranscriptSegment.start_ms.asc(), TranscriptSegment.end_ms.asc())
        ).all()
    )

    # Clear previous overlap groups before re-computing
    db.execute(delete(OverlapGroup).where(OverlapGroup.meeting_id == meeting.id))
    for seg in db_segments:
        seg.is_overlap = False
        seg.overlap_group_id = None
    db.commit()

    seg_likes = [
        SegmentLike(
            id=s.id,
            speaker_name=s.speaker_name,
            participant_id=s.participant_id,
            start_ms=s.start_ms,
            end_ms=s.end_ms,
            text=s.text,
            words=s.words,
        )
        for s in db_segments
    ]

    cleaned_likes, overlap_groups = detect_and_resolve_overlaps(
        seg_likes, threshold_ms=overlap_threshold_ms
    )

    for grp in overlap_groups:
        db.add(
            OverlapGroup(
                id=grp.id,
                meeting_id=meeting.id,
                start_ms=grp.start_ms,
                end_ms=grp.end_ms,
                overlap_type=grp.overlap_type,
                participant_ids=grp.participant_ids,
            )
        )
    db.flush()

    like_by_id = {sl.id: sl for sl in cleaned_likes}
    seg_by_id = {s.id: s for s in db_segments}
    for sl in seg_likes:
        db_seg = seg_by_id[sl.id]
        db_seg.is_overlap = sl.is_overlap
        db_seg.overlap_group_id = sl.overlap_group_id
        if sl.id in like_by_id:
            db_seg.text = like_by_id[sl.id].text
            db_seg.end_ms = like_by_id[sl.id].end_ms
            db_seg.words = like_by_id[sl.id].words

    turn_inputs = [
        TurnInput(
            id=sl.id,
            participant_id=sl.participant_id,
            speaker_name=sl.speaker_name,
            speaker_source=seg_by_id[sl.id].speaker_source or SpeakerSource.UNKNOWN,
            speaker_confidence=seg_by_id[sl.id].speaker_confidence,
            start_ms=sl.start_ms,
            end_ms=sl.end_ms,
            text=sl.text,
            is_overlap=sl.is_overlap,
            overlap_group_id=sl.overlap_group_id,
        )
        for sl in cleaned_likes
    ]
    turns = merge_segments_into_turns(turn_inputs)
    stats = compute_meeting_stats(turn_inputs, overlap_groups, turns)

    # Update participant talk_time_sec
    talk_lookup = {s["speaker_name"]: s["talk_time_sec"] for s in stats["speakers"]}
    participants = list(
        db.scalars(select(Participant).where(Participant.meeting_id == meeting.id)).all()
    )
    for p in participants:
        if p.display_name in talk_lookup:
            p.talk_time_sec = float(talk_lookup[p.display_name])

    meeting.meeting_stats = stats
    if meeting.status == MeetingStatus.PROCESSING:
        meeting.status = MeetingStatus.COMPLETED
    db.commit()
    return stats
