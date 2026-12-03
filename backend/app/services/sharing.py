from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.features import MeetingShare
from app.models.intelligence import Summary
from app.models.meeting import Meeting, TranscriptSegment


def _hash_share_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return f"{salt.hex()}:{dk.hex()}"


def _verify_share_password(password: str, stored: str) -> bool:
    if ":" not in stored:
        return False
    salt_hex, dk_hex = stored.split(":", 1)
    try:
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return hmac.compare_digest(actual, expected)


def create_meeting_share(
    db: Session,
    meeting: Meeting,
    password: str | None = None,
    expires_at: datetime | None = None,
) -> MeetingShare:
    """Create a read-only shareable link for a meeting with optional password protection."""
    token = secrets.token_urlsafe(16)
    share = MeetingShare(
        meeting_id=meeting.id,
        share_token=token,
        password_hash=_hash_share_password(password) if password else None,
        expires_at=expires_at,
    )
    db.add(share)
    db.commit()
    db.refresh(share)
    return share


def fetch_shared_meeting(
    db: Session,
    share_token: str,
    password: str | None = None,
) -> tuple[Meeting, Summary | None, list[TranscriptSegment]]:
    """Validate share token (and optional password) and return read-only meeting data."""
    share = db.scalar(select(MeetingShare).where(MeetingShare.share_token == share_token))
    if share is None:
        raise LookupError("Share link not found.")
    if share.expires_at is not None and share.expires_at < datetime.now(UTC):
        raise PermissionError("Share link has expired.")
    if share.password_hash is not None and (
        not password or not _verify_share_password(password, share.password_hash)
    ):
        raise PermissionError("Password required or incorrect.")

    meeting = db.get(Meeting, share.meeting_id)
    if meeting is None:
        raise LookupError("Meeting not found.")

    summary = db.scalar(select(Summary).where(Summary.meeting_id == meeting.id))
    segments = list(
        db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.meeting_id == meeting.id)
            .order_by(TranscriptSegment.start_ms.asc())
        ).all()
    )
    return meeting, summary, segments
