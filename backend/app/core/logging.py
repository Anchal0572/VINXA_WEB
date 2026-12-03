from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
meeting_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("meeting_id", default="-")

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"whsec_[A-Za-z0-9+/=_-]+"), "whsec_[REDACTED]"),
    (re.compile(r"re_[A-Za-z0-9_-]{8,}"), "re_[REDACTED]"),
    (re.compile(r"AIza[0-9A-Za-z_-]{20,}"), "AIza[REDACTED]"),
    (re.compile(r"sk-[A-Za-z0-9_-]{16,}"), "sk-[REDACTED]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._-]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"([?&]key=)[^&\s\"']+"), r"\1[REDACTED]"),
    (
        re.compile(r"(password|secret|api_key|token)=([^\s,;\"']+)", re.IGNORECASE),
        r"\1=[REDACTED]",
    ),
)


def redact_secrets(text: str) -> str:
    """Redact known secret/token patterns from log strings."""
    cleaned = text
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


class JsonFormatter(logging.Formatter):
    """Structured JSON log formatter including request_id, meeting_id, and secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        """Format log record as a single-line JSON string with secrets redacted."""
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_secrets(record.getMessage()),
            "request_id": request_id_ctx.get("-"),
            "meeting_id": meeting_id_ctx.get("-"),
        }
        if record.exc_info:
            payload["exception"] = redact_secrets(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger with structured JSON output to stdout."""
    root = logging.getLogger()
    root.setLevel(level.upper())

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    root.handlers.clear()
    root.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    """Return a module-scoped logger."""
    return logging.getLogger(name)
