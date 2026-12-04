from __future__ import annotations

import os
from collections.abc import Generator

import pytest

# Ensure tests run deterministically in mock mode with predictable test secrets,
# even when a developer's local .env has live API keys and MOCK_MODE=false.
os.environ["MOCK_MODE"] = "true"
os.environ["PUBLIC_BASE_URL"] = "http://localhost:8000"
os.environ["RECALL_WEBHOOK_SECRET"] = ""
os.environ["REQUIRE_AUTH"] = "false"
os.environ["RATE_LIMIT_ENABLED"] = "false"

from app.core.config import get_settings  # noqa: E402

get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _reset_settings_cache() -> Generator[None, None, None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
