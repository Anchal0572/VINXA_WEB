from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

from app.models.enums import MeetingPlatform

_MEET_DOMAINS = ("meet.google.com",)
_ZOOM_DOMAINS = ("zoom.us",)
_TEAMS_DOMAINS = ("teams.microsoft.com", "teams.live.com")
_OTHER_ALLOWED_DOMAINS = ("whereby.com", "webex.com")


def _matches_domain(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def detect_platform_and_validate_url(meeting_url: str) -> MeetingPlatform:
    """Validate a meeting URL against known conferencing domains (SSRF protection).

    Raises:
        ValueError: If the URL is malformed, uses a disallowed scheme/port/userinfo,
            points to an IP literal/internal host, or is not on the meeting domain allowlist.
    """
    cleaned = meeting_url.strip()
    if len(cleaned) > 2048:
        raise ValueError("Invalid meeting URL: URL exceeds maximum length.")

    parsed = urlparse(cleaned)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Invalid meeting URL: must be a valid https:// URL.")

    if parsed.username or parsed.password:
        raise ValueError("Invalid meeting URL: credentials in URL are not allowed.")

    if parsed.port not in (None, 443):
        raise ValueError("Invalid meeting URL: non-standard ports are not allowed.")

    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(".local") or _is_ip_literal(host):
        raise ValueError("Invalid meeting URL: internal or IP hosts are not allowed.")

    if any(_matches_domain(host, d) for d in _MEET_DOMAINS):
        return MeetingPlatform.MEET
    if any(_matches_domain(host, d) for d in _ZOOM_DOMAINS):
        return MeetingPlatform.ZOOM
    if any(_matches_domain(host, d) for d in _TEAMS_DOMAINS):
        return MeetingPlatform.TEAMS
    if any(_matches_domain(host, d) for d in _OTHER_ALLOWED_DOMAINS):
        return MeetingPlatform.OTHER

    raise ValueError(
        "Unsupported meeting domain: only Google Meet, Zoom, Microsoft Teams, Webex, "
        "and Whereby URLs are allowed."
    )
