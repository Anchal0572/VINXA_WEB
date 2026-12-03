from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

_BACKCHANNEL_PHRASES = {
    "hmm",
    "hm",
    "mhm",
    "mhmm",
    "uh-huh",
    "uh huh",
    "yeah",
    "yep",
    "yes",
    "ok",
    "okay",
    "right",
    "sure",
    "got it",
    "i see",
    "makes sense",
    "true",
}


@dataclass(slots=True)
class SegmentLike:
    """In-memory representation of a transcript segment for overlap & turn processing."""

    id: uuid.UUID
    speaker_name: str
    participant_id: uuid.UUID | None
    start_ms: int
    end_ms: int
    text: str
    words: list[dict[str, Any]] | None = None
    is_overlap: bool = False
    overlap_group_id: uuid.UUID | None = None
    backchannels: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class OverlapGroupResult:
    """Detected overlap cluster with classification."""

    id: uuid.UUID
    start_ms: int
    end_ms: int
    overlap_type: str  # interruption | backchannel | crosstalk
    participant_ids: list[uuid.UUID]
    segment_ids: list[uuid.UUID]


def is_backchannel_segment(seg: SegmentLike, max_duration_ms: int = 1500) -> bool:
    """Return True if segment is a short acknowledgement under max_duration_ms."""
    duration = seg.end_ms - seg.start_ms
    if duration >= max_duration_ms:
        return False
    normalized = re.sub(r"[^\w\s-]", "", seg.text.strip().lower()).strip()
    if normalized in _BACKCHANNEL_PHRASES:
        return True
    words = normalized.split()
    return len(words) <= 2 and all(w in _BACKCHANNEL_PHRASES for w in words)


def _intersection_ms(a: SegmentLike, b: SegmentLike) -> int:
    return max(0, min(a.end_ms, b.end_ms) - max(a.start_ms, b.start_ms))


def _classify_cluster(cluster: list[SegmentLike]) -> str:
    """Classify an overlap cluster as backchannel, crosstalk, or interruption."""
    ordered = sorted(cluster, key=lambda s: (s.start_ms, s.end_ms))
    primary = ordered[0]
    others = ordered[1:]

    if others and all(is_backchannel_segment(s) for s in others):
        return "backchannel"

    # Compute max pairwise overlap duration
    max_ov = 0
    for i in range(len(ordered)):
        for j in range(i + 1, len(ordered)):
            if ordered[i].speaker_name != ordered[j].speaker_name:
                max_ov = max(max_ov, _intersection_ms(ordered[i], ordered[j]))

    if max_ov > 2000:
        return "crosstalk"

    # Interruption: B starts while A is mid-sentence and A stops soon after B starts
    second = others[0]
    if second.start_ms > primary.start_ms and (primary.end_ms - second.start_ms) <= 2000:
        return "interruption"

    return "interruption"


def detect_and_resolve_overlaps(
    segments: list[SegmentLike],
    threshold_ms: int = 300,
    enable_llm_repair: bool = False,
    llm_repair_fn: Callable[[list[SegmentLike]], list[SegmentLike]] | None = None,
) -> tuple[list[SegmentLike], list[OverlapGroupResult]]:
    """Detect overlapping speech using a sweep-line algorithm, classify, and clean backchannels.

    - Preserves all original words/timestamps.
    - Re-joins a main speaker's split sentence when only a short backchannel occurred in between.
    - Flags overlapping segments with is_overlap=True and overlap_group_id.
    """
    if not segments:
        return [], []

    ordered = sorted(segments, key=lambda s: (s.start_ms, s.end_ms))
    n = len(ordered)

    # Build adjacency of segments from different speakers intersecting > threshold_ms
    adj: list[list[int]] = [[] for _ in range(n)]
    active_indices: list[int] = []

    for i, cur in enumerate(ordered):
        # Sweep-line: drop active segments that ended before cur.start_ms - threshold_ms
        active_indices = [idx for idx in active_indices if ordered[idx].end_ms > cur.start_ms]
        for prev_idx in active_indices:
            prev = ordered[prev_idx]
            if prev.speaker_name == cur.speaker_name:
                continue
            if _intersection_ms(prev, cur) > threshold_ms:
                adj[prev_idx].append(i)
                adj[i].append(prev_idx)
        active_indices.append(i)

    # Connected components -> overlap_groups
    visited = [False] * n
    groups: list[OverlapGroupResult] = []
    backchannel_ids: set[uuid.UUID] = set()

    for i in range(n):
        if visited[i] or not adj[i]:
            continue
        stack = [i]
        comp_indices: list[int] = []
        visited[i] = True
        while stack:
            node = stack.pop()
            comp_indices.append(node)
            for nxt in adj[node]:
                if not visited[nxt]:
                    visited[nxt] = True
                    stack.append(nxt)

        cluster = [ordered[idx] for idx in sorted(comp_indices)]
        overlap_type = _classify_cluster(cluster)
        group_id = uuid.uuid4()

        p_ids = list(
            {s.participant_id for s in cluster if s.participant_id is not None}
        )
        groups.append(
            OverlapGroupResult(
                id=group_id,
                start_ms=min(s.start_ms for s in cluster),
                end_ms=max(s.end_ms for s in cluster),
                overlap_type=overlap_type,
                participant_ids=p_ids,
                segment_ids=[s.id for s in cluster],
            )
        )

        for seg in cluster:
            seg.is_overlap = True
            seg.overlap_group_id = group_id

        if overlap_type == "backchannel":
            primary = min(cluster, key=lambda s: (s.start_ms, -(s.end_ms - s.start_ms)))
            for seg in cluster:
                if seg.id != primary.id and is_backchannel_segment(seg):
                    backchannel_ids.add(seg.id)
                    primary.backchannels.append(
                        {
                            "speaker_name": seg.speaker_name,
                            "text": seg.text,
                            "start_ms": seg.start_ms,
                            "end_ms": seg.end_ms,
                        }
                    )
        elif overlap_type == "crosstalk" and enable_llm_repair and llm_repair_fn is not None:
            repaired = llm_repair_fn(cluster)
            for orig, rep in zip(cluster, repaired, strict=False):
                orig.text = rep.text

    # Re-join main speaker sentences that were split only by a backchannel
    cleaned: list[SegmentLike] = []
    for seg in ordered:
        if seg.id in backchannel_ids:
            continue
        if (
            cleaned
            and cleaned[-1].speaker_name == seg.speaker_name
            and cleaned[-1].backchannels
            and (seg.start_ms - cleaned[-1].end_ms) <= 1500
        ):
            prev = cleaned[-1]
            prev.text = f"{prev.text.rstrip()} {seg.text.lstrip()}".strip()
            prev.end_ms = max(prev.end_ms, seg.end_ms)
            if prev.words is not None or seg.words is not None:
                prev.words = (prev.words or []) + (seg.words or [])
            prev.backchannels.extend(seg.backchannels)
            continue
        cleaned.append(seg)

    return cleaned, groups
