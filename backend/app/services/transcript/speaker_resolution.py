from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass

from app.models.enums import SpeakerSource

_BOT_NAME_TOKENS = ("vinxa notetaker", "notetaker bot", "recall.ai", "vinxa bot")
_ANONYMOUS_LABELS = {"", "guest", "anonymous", "unknown", "unknown speaker"}


@dataclass(slots=True)
class ParticipantRecord:
    """Normalized participant identity for speaker resolution."""

    id: uuid.UUID | None
    platform_participant_id: str | None
    display_name: str
    email: str | None = None
    is_host: bool = False
    is_bot: bool = False


@dataclass(slots=True)
class ActiveSpeakerWindow:
    """Time interval during which a participant was the active speaker."""

    start_ms: int
    end_ms: int
    platform_participant_id: str | None = None
    display_name: str | None = None


@dataclass(slots=True)
class RawUtterance:
    """Raw utterance input before speaker attribution."""

    start_ms: int
    end_ms: int
    text: str
    platform_participant_id: str | None = None
    participant_name: str | None = None
    has_separate_stream: bool = False
    diarization_label: str | None = None
    is_bot: bool = False


@dataclass(slots=True)
class ResolvedSpeaker:
    """Result of the 4-tier speaker resolution strategy chain."""

    participant_id: uuid.UUID | None
    speaker_name: str
    speaker_source: SpeakerSource
    speaker_confidence: float
    excluded: bool = False


def is_bot_participant(name: str | None, is_bot_flag: bool = False) -> bool:
    """Return True if the participant represents the recording bot itself."""
    if is_bot_flag:
        return True
    if not name:
        return False
    lowered = name.strip().lower()
    return any(token in lowered for token in _BOT_NAME_TOKENS)


def _is_generic_or_anonymous(name: str | None) -> bool:
    if not name:
        return True
    lowered = name.strip().lower()
    if lowered in _ANONYMOUS_LABELS:
        return True
    return lowered.startswith("speaker ") and len(lowered) <= 12


def _format_generic_label(label: str) -> str:
    cleaned = label.strip()
    if cleaned.lower().startswith("speaker"):
        return cleaned.title()
    return f"Speaker {cleaned.upper()}"


def normalize_participants(
    participants: list[ParticipantRecord],
) -> tuple[dict[str, ParticipantRecord], dict[str, ParticipantRecord]]:
    """Merge rejoining participants and disambiguate duplicate display names.

    Returns:
        - by_platform_id: mapping from platform_participant_id -> canonical ParticipantRecord
        - by_name_lower: mapping from canonical display_name.lower() -> ParticipantRecord
    """
    canonical_by_identity: dict[tuple[str, str], ParticipantRecord] = {}
    by_platform_id: dict[str, ParticipantRecord] = {}
    by_name_lower: dict[str, ParticipantRecord] = {}
    name_counts: Counter[str] = Counter()

    for p in participants:
        if is_bot_participant(p.display_name, p.is_bot):
            continue

        norm_name = p.display_name.strip() or "Unknown Speaker"
        norm_email = (p.email or "").strip().lower()

        # Merge rejoining participant if same (name, email) or same email
        identity_key = (norm_name.lower(), norm_email)
        if identity_key in canonical_by_identity and (
            norm_email or not _is_generic_or_anonymous(norm_name)
        ):
            canonical = canonical_by_identity[identity_key]
            if p.platform_participant_id:
                by_platform_id[p.platform_participant_id] = canonical
            continue

        # Disambiguate distinct participants sharing the exact same display name
        # (different emails, or distinct platform_participant_ids when emails differ).
        base_lower = norm_name.lower()
        name_counts[base_lower] += 1
        final_name = norm_name
        if name_counts[base_lower] > 1:
            final_name = f"{norm_name} ({name_counts[base_lower]})"

        canonical = ParticipantRecord(
            id=p.id,
            platform_participant_id=p.platform_participant_id,
            display_name=final_name,
            email=p.email,
            is_host=p.is_host,
            is_bot=False,
        )
        canonical_by_identity[identity_key] = canonical
        if p.platform_participant_id:
            by_platform_id[p.platform_participant_id] = canonical
        by_name_lower[final_name.lower()] = canonical

    return by_platform_id, by_name_lower


def _overlap_ms(a_start: int, a_end: int, b_start: int, b_end: int) -> int:
    return max(0, min(a_end, b_end) - max(a_start, b_start))


def build_machine_label_map(
    utterances: list[RawUtterance],
    active_windows: list[ActiveSpeakerWindow],
    by_platform_id: dict[str, ParticipantRecord],
    by_name_lower: dict[str, ParticipantRecord],
    min_vote_confidence: float = 0.5,
) -> dict[str, tuple[ParticipantRecord, float]]:
    """Map STT machine diarization labels (A, B, ...) to real names via co-occurrence voting."""
    votes: dict[str, Counter[str]] = defaultdict(Counter)
    totals: Counter[str] = Counter()

    for utt in utterances:
        if not utt.diarization_label:
            continue
        label = utt.diarization_label.strip()
        for win in active_windows:
            ov = _overlap_ms(utt.start_ms, utt.end_ms, win.start_ms, win.end_ms)
            if ov <= 0:
                continue
            speaker_key = win.platform_participant_id or (win.display_name or "").strip().lower()
            if speaker_key:
                votes[label][speaker_key] += ov
                totals[label] += ov

    resolved_map: dict[str, tuple[ParticipantRecord, float]] = {}
    for label, counter in votes.items():
        if not counter or totals[label] <= 0:
            continue
        best_key, best_ov = counter.most_common(1)[0]
        confidence = round(min(0.88, best_ov / totals[label]), 3)
        if confidence < min_vote_confidence:
            continue
        participant = by_platform_id.get(best_key) or by_name_lower.get(best_key.lower())
        if participant is not None:
            resolved_map[label] = (participant, confidence)

    return resolved_map


class SpeakerResolver:
    """4-tier speaker resolution strategy chain."""

    def __init__(
        self,
        participants: list[ParticipantRecord],
        active_windows: list[ActiveSpeakerWindow] | None = None,
        utterances_for_voting: list[RawUtterance] | None = None,
    ) -> None:
        self.by_platform_id, self.by_name_lower = normalize_participants(participants)
        self.active_windows = sorted(active_windows or [], key=lambda w: w.start_ms)
        self.machine_label_map = build_machine_label_map(
            utterances=utterances_for_voting or [],
            active_windows=self.active_windows,
            by_platform_id=self.by_platform_id,
            by_name_lower=self.by_name_lower,
        )

    def resolve(self, utterance: RawUtterance) -> ResolvedSpeaker:
        """Resolve speaker identity, source strategy, and confidence in [0, 1]."""
        if is_bot_participant(utterance.participant_name, utterance.is_bot):
            return ResolvedSpeaker(
                participant_id=None,
                speaker_name=utterance.participant_name or "Vinxa Notetaker",
                speaker_source=SpeakerSource.UNKNOWN,
                speaker_confidence=1.0,
                excluded=True,
            )

        # Strategy 1: participant_stream (Recall "perfect diarization" separate streams)
        if utterance.has_separate_stream or (
            utterance.platform_participant_id is not None
            and not _is_generic_or_anonymous(utterance.participant_name)
        ):
            matched = (
                self.by_platform_id.get(utterance.platform_participant_id)
                if utterance.platform_participant_id
                else None
            )
            if matched is None and utterance.participant_name:
                matched = self.by_name_lower.get(utterance.participant_name.strip().lower())

            if matched is not None:
                return ResolvedSpeaker(
                    participant_id=matched.id,
                    speaker_name=matched.display_name,
                    speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                    speaker_confidence=0.95,
                )
            if utterance.participant_name and not _is_generic_or_anonymous(
                utterance.participant_name
            ):
                return ResolvedSpeaker(
                    participant_id=None,
                    speaker_name=utterance.participant_name.strip(),
                    speaker_source=SpeakerSource.PARTICIPANT_STREAM,
                    speaker_confidence=0.92,
                )

        # Strategy 2: active_speaker timeline coverage
        dur = max(1, utterance.end_ms - utterance.start_ms)
        if self.active_windows and not utterance.diarization_label:
            best_win: ActiveSpeakerWindow | None = None
            best_ov = 0
            for win in self.active_windows:
                ov = _overlap_ms(utterance.start_ms, utterance.end_ms, win.start_ms, win.end_ms)
                if ov > best_ov:
                    best_ov = ov
                    best_win = win
            if best_win is not None and best_ov > 0:
                coverage = min(1.0, best_ov / dur)
                conf = round(max(0.45, min(0.90, coverage * 0.90)), 3)
                matched = (
                    self.by_platform_id.get(best_win.platform_participant_id)
                    if best_win.platform_participant_id
                    else None
                )
                if matched is None and best_win.display_name:
                    matched = self.by_name_lower.get(best_win.display_name.strip().lower())

                if matched is not None:
                    return ResolvedSpeaker(
                        participant_id=matched.id,
                        speaker_name=matched.display_name,
                        speaker_source=SpeakerSource.ACTIVE_SPEAKER,
                        speaker_confidence=conf,
                    )
                if best_win.display_name and not _is_generic_or_anonymous(best_win.display_name):
                    return ResolvedSpeaker(
                        participant_id=None,
                        speaker_name=best_win.display_name.strip(),
                        speaker_source=SpeakerSource.ACTIVE_SPEAKER,
                        speaker_confidence=conf,
                    )

        # Strategy 3: machine_diarization labels (A, B, C...) with co-occurrence voting
        if utterance.diarization_label:
            label = utterance.diarization_label.strip()
            voted = self.machine_label_map.get(label)
            if voted is not None:
                matched, conf = voted
                return ResolvedSpeaker(
                    participant_id=matched.id,
                    speaker_name=matched.display_name,
                    speaker_source=SpeakerSource.MACHINE_DIARIZATION,
                    speaker_confidence=conf,
                )
            return ResolvedSpeaker(
                participant_id=None,
                speaker_name=_format_generic_label(label),
                speaker_source=SpeakerSource.MACHINE_DIARIZATION,
                speaker_confidence=0.40,
            )

        # Strategy 4: unknown fallback
        return ResolvedSpeaker(
            participant_id=None,
            speaker_name="Unknown Speaker",
            speaker_source=SpeakerSource.UNKNOWN,
            speaker_confidence=0.20,
        )
