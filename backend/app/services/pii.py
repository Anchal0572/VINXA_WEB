from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.meeting import Meeting
from app.models.user import User

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
_AADHAAR_RE = re.compile(r"\b[2-9][0-9]{3}[\s-][0-9]{4}[\s-][0-9]{4}\b")
_CARD_RE = re.compile(r"\b(?:\d{4}[\s-]){3}\d{4}\b|\b\d{16}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+91[\s-]?[6-9]\d{9}|\+\d{1,3}[\s-]?\(?\d{3}\)?[\s-]?\d{3}[\s-]?\d{4}|"
    r"\(\d{3}\)[\s-]?\d{3}[\s-]?\d{4}|[6-9]\d{9})\b"
)


def _luhn_valid(digits: str) -> bool:
    total = 0
    reverse = digits[::-1]
    for idx, ch in enumerate(reverse):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def redact_pii_text(text: str) -> str:
    """Mask emails, phone numbers, card numbers, Aadhaar, and PAN IDs in text.

    Plain numbers like '2024', '500ms', or '10000' are preserved untouched.
    """
    if not text:
        return text

    masked = _EMAIL_RE.sub("[EMAIL]", text)
    masked = _PAN_RE.sub("[PAN]", masked)

    def _card_sub(m: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn_valid(digits):
            return "[CARD]"
        # Also mask formatted 4-4-4-4 card-like sequences
        if re.fullmatch(r"\d{4}[\s-]\d{4}[\s-]\d{4}[\s-]\d{4}", m.group(0)):
            return "[CARD]"
        return m.group(0)

    masked = _CARD_RE.sub(_card_sub, masked)
    masked = _AADHAAR_RE.sub("[AADHAAR]", masked)
    masked = _PHONE_RE.sub("[PHONE]", masked)
    return masked


def _derive_key() -> bytes:
    secret = get_settings().JWT_SECRET.encode("utf-8")
    return hashlib.sha256(b"vinxa-pii-at-rest:" + secret).digest()


def encrypt_pii_text(plaintext: str) -> str:
    """Encrypt original text at rest using authenticated keystream (nonce + cipher + HMAC)."""
    key = _derive_key()
    nonce = os.urandom(16)
    data = plaintext.encode("utf-8")
    keystream = bytearray()
    counter = 0
    while len(keystream) < len(data):
        block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        keystream.extend(block)
        counter += 1
    cipher = bytes(a ^ b for a, b in zip(data, keystream[: len(data)], strict=True))
    mac = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + mac + cipher).decode("ascii")


def decrypt_pii_text(token: str) -> str:
    """Decrypt original PII text encrypted by encrypt_pii_text."""
    raw = base64.urlsafe_b64decode(token.encode("ascii"))
    if len(raw) < 48:
        raise ValueError("Invalid encrypted PII payload.")
    nonce, mac, cipher = raw[:16], raw[16:48], raw[48:]
    key = _derive_key()
    expected_mac = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected_mac):
        raise ValueError("PII integrity verification failed.")
    keystream = bytearray()
    counter = 0
    while len(keystream) < len(cipher):
        block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        keystream.extend(block)
        counter += 1
    plain = bytes(a ^ b for a, b in zip(cipher, keystream[: len(cipher)], strict=True))
    return plain.decode("utf-8")


def should_redact_pii(db: Session, meeting: Meeting) -> tuple[bool, bool]:
    """Return (redaction_enabled, keep_original) resolving meeting override then user global."""
    owner = db.get(User, meeting.owner_id)
    global_enabled = bool(owner.pii_redaction_enabled) if owner else False
    global_keep = bool(owner.pii_keep_original) if owner else False

    enabled = (
        meeting.pii_redaction_enabled
        if meeting.pii_redaction_enabled is not None
        else global_enabled
    )
    keep = (
        meeting.pii_keep_original
        if meeting.pii_keep_original is not None
        else global_keep
    )
    return enabled, keep
