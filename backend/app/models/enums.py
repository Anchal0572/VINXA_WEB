from __future__ import annotations

from enum import StrEnum


class MeetingPlatform(StrEnum):
    """Supported video conferencing platforms."""

    MEET = "meet"
    ZOOM = "zoom"
    TEAMS = "teams"
    OTHER = "other"


class MeetingStatus(StrEnum):
    """Lifecycle states of a meeting bot and its processing pipeline."""

    SCHEDULED = "scheduled"
    JOINING = "joining"
    IN_CALL = "in_call"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class SpeakerSource(StrEnum):
    """Origin of speaker attribution for a transcript segment."""

    PARTICIPANT_STREAM = "participant_stream"
    ACTIVE_SPEAKER = "active_speaker"
    MACHINE_DIARIZATION = "machine_diarization"
    UNKNOWN = "unknown"


class ActionItemStatus(StrEnum):
    """Completion state of an extracted action item."""

    OPEN = "open"
    DONE = "done"


class ChatScope(StrEnum):
    """Retrieval scope for a RAG chat session."""

    ALL = "all"
    MEETING = "meeting"
    SELECTED = "selected"


class CommitmentStatus(StrEnum):
    """Lifecycle status of a cross-meeting commitment."""

    OPEN = "open"
    DONE = "done"
    OVERDUE = "overdue"
    UNCLEAR = "unclear"
