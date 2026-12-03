from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from app.models.enums import SpeakerSource
from app.services.transcript.overlap import OverlapGroupResult


@dataclass(slots=True)
class TurnInput:
    """Segment input for turn merging and analytics."""

    id: uuid.UUID
    participant_id: uuid.UUID | None
    speaker_name: str
    speaker_source: SpeakerSource
    speaker_confidence: float
    start_ms: int
    end_ms: int
    text: str
    is_overlap: bool = False
    overlap_group_id: uuid.UUID | None = None


@dataclass(slots=True)
class MergedTurn:
    """Logical speaker turn combining consecutive segments within max_gap_ms."""

    segment_ids: list[uuid.UUID]
    participant_id: uuid.UUID | None
    speaker_name: str
    speaker_source: SpeakerSource
    speaker_confidence: float
    start_ms: int
    end_ms: int
    text: str
    is_overlap: bool = False
    overlap_group_id: uuid.UUID | None = None
    backchannels: list[dict[str, Any]] = field(default_factory=list)


def merge_segments_into_turns(
    segments: list[TurnInput],
    max_gap_ms: int = 1500,
) -> list[MergedTurn]:
    """Merge consecutive segments from the same speaker when gap < max_gap_ms."""
    if not segments:
        return []

    ordered = sorted(segments, key=lambda s: (s.start_ms, s.end_ms))
    turns: list[MergedTurn] = []

    for seg in ordered:
        if (
            turns
            and turns[-1].speaker_name == seg.speaker_name
            and (seg.start_ms - turns[-1].end_ms) < max_gap_ms
            and not (seg.is_overlap and seg.overlap_group_id != turns[-1].overlap_group_id)
        ):
            cur = turns[-1]
            cur.segment_ids.append(seg.id)
            cur.end_ms = max(cur.end_ms, seg.end_ms)
            cur.text = f"{cur.text.rstrip()} {seg.text.lstrip()}".strip()
            cur.speaker_confidence = round(
                (cur.speaker_confidence + seg.speaker_confidence) / 2.0, 3
            )
            cur.is_overlap = cur.is_overlap or seg.is_overlap
            if cur.overlap_group_id is None:
                cur.overlap_group_id = seg.overlap_group_id
        else:
            turns.append(
                MergedTurn(
                    segment_ids=[seg.id],
                    participant_id=seg.participant_id,
                    speaker_name=seg.speaker_name,
                    speaker_source=seg.speaker_source,
                    speaker_confidence=seg.speaker_confidence,
                    start_ms=seg.start_ms,
                    end_ms=seg.end_ms,
                    text=seg.text,
                    is_overlap=seg.is_overlap,
                    overlap_group_id=seg.overlap_group_id,
                )
            )

    return turns


def compute_meeting_stats(
    segments: list[TurnInput],
    overlap_groups: list[OverlapGroupResult],
    turns: list[MergedTurn],
) -> dict[str, Any]:
    """Compute talk time, interruption counts, longest monologue, and speaking share."""
    talk_ms: dict[str, int] = defaultdict(int)
    for seg in segments:
        dur = max(0, seg.end_ms - seg.start_ms)
        talk_ms[seg.speaker_name] += dur

    total_talk_ms = sum(talk_ms.values()) or 1

    longest_monologue_ms = 0
    longest_speaker = ""
    for turn in turns:
        dur = max(0, turn.end_ms - turn.start_ms)
        if dur > longest_monologue_ms:
            longest_monologue_ms = dur
            longest_speaker = turn.speaker_name

    interruption_count = sum(1 for g in overlap_groups if g.overlap_type == "interruption")
    backchannel_count = sum(1 for g in overlap_groups if g.overlap_type == "backchannel")
    crosstalk_count = sum(1 for g in overlap_groups if g.overlap_type == "crosstalk")

    # Attribute interruptions to the second (interrupting) speaker in each interruption group
    seg_by_id = {s.id: s for s in segments}
    interruptions_by_speaker: dict[str, int] = defaultdict(int)
    for g in overlap_groups:
        if g.overlap_type != "interruption" or len(g.segment_ids) < 2:
            continue
        group_segs = [seg_by_id[sid] for sid in g.segment_ids if sid in seg_by_id]
        if len(group_segs) >= 2:
            group_segs.sort(key=lambda s: s.start_ms)
            interruptions_by_speaker[group_segs[1].speaker_name] += 1

    speakers_stats: list[dict[str, Any]] = []
    for name, ms in sorted(talk_ms.items(), key=lambda item: -item[1]):
        speakers_stats.append(
            {
                "speaker_name": name,
                "talk_time_sec": round(ms / 1000.0, 2),
                "speaking_share_pct": round((ms / total_talk_ms) * 100.0, 1),
                "interruptions_initiated": interruptions_by_speaker.get(name, 0),
            }
        )

    return {
        "total_talk_time_sec": round(sum(talk_ms.values()) / 1000.0, 2),
        "turn_count": len(turns),
        "segment_count": len(segments),
        "overlap_summary": {
            "total_groups": len(overlap_groups),
            "interruptions": interruption_count,
            "backchannels": backchannel_count,
            "crosstalk": crosstalk_count,
        },
        "longest_monologue": {
            "speaker_name": longest_speaker,
            "duration_sec": round(longest_monologue_ms / 1000.0, 2),
        },
        "speakers": speakers_stats,
    }
