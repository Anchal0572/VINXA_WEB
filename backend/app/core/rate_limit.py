from __future__ import annotations

import threading
import time
from collections import defaultdict

import redis.asyncio as aioredis

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_MEMORY_LOCK = threading.Lock()
_MEMORY_WINDOWS: dict[str, list[float]] = defaultdict(list)


def reset_memory_rate_limiter() -> None:
    """Clear in-memory sliding-window buckets (useful for tests)."""
    with _MEMORY_LOCK:
        _MEMORY_WINDOWS.clear()


def _check_memory_limit(key: str, limit: int, window_sec: int = 60) -> tuple[bool, int]:
    now = time.monotonic()
    cutoff = now - window_sec
    with _MEMORY_LOCK:
        timestamps = [ts for ts in _MEMORY_WINDOWS[key] if ts > cutoff]
        if len(timestamps) >= limit:
            retry_after = max(1, int(window_sec - (now - timestamps[0])))
            _MEMORY_WINDOWS[key] = timestamps
            return False, retry_after
        timestamps.append(now)
        _MEMORY_WINDOWS[key] = timestamps
        return True, 0


async def check_rate_limit(key: str, limit: int, window_sec: int = 60) -> tuple[bool, int]:
    """Return (allowed, retry_after_sec) using Redis fixed-window with memory fallback."""
    settings = get_settings()
    if limit <= 0:
        return True, 0

    try:
        client = aioredis.Redis.from_url(
            settings.REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
        )
        try:
            bucket = int(time.time() // window_sec)
            redis_key = f"rl:{key}:{bucket}"
            count = await client.incr(redis_key)
            if count == 1:
                await client.expire(redis_key, window_sec + 5)
            if count > limit:
                ttl = await client.ttl(redis_key)
                return False, max(1, int(ttl if ttl and ttl > 0 else window_sec))
            return True, 0
        finally:
            await client.aclose()
    except Exception as exc:
        logger.debug("Redis rate limiter fallback to memory: %s", exc)
        return _check_memory_limit(key, limit, window_sec)
