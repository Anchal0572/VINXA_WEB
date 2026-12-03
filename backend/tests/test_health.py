from __future__ import annotations

from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.workers.worker import check_redis_connection, on_startup, ping_task

client = TestClient(app)


def test_health_endpoint_returns_ok() -> None:
    """GET /health returns 200 and expected service metadata when DB is healthy."""
    with patch("app.api.health.check_db_connection", return_value=True):
        response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["database"] == "ok"
    assert payload["service"] == "VINXA"
    assert "X-Request-ID" in response.headers


def test_health_endpoint_returns_503_when_db_down() -> None:
    """GET /health returns 503 degraded when DB connectivity fails."""
    with patch("app.api.health.check_db_connection", side_effect=RuntimeError("db down")):
        response = client.get("/health")
    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["database"] == "unavailable"


def test_request_id_header_is_preserved() -> None:
    """Caller-supplied X-Request-ID is echoed back in response headers."""
    with patch("app.api.health.check_db_connection", return_value=True):
        response = client.get("/health", headers={"X-Request-ID": "test-req-123"})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "test-req-123"


def test_not_found_uses_structured_error_shape() -> None:
    """404 responses use the global structured error schema."""
    response = client.get("/nonexistent-route")
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "http_error"
    assert "request_id" in body["error"]


async def test_worker_startup_and_ping_task() -> None:
    """Worker startup pings Redis and executes ping_task."""
    fake_redis = AsyncMock()
    fake_redis.ping = AsyncMock(return_value=True)

    await on_startup({"redis": fake_redis})
    fake_redis.ping.assert_awaited_once()
    assert await ping_task({}) == "pong"


async def test_check_redis_connection_uses_pool() -> None:
    """check_redis_connection pings Redis and closes the pool."""
    fake_pool = AsyncMock()
    fake_pool.ping = AsyncMock(return_value=True)
    fake_pool.close = AsyncMock()

    with patch("app.workers.worker.create_pool", AsyncMock(return_value=fake_pool)):
        assert await check_redis_connection("redis://localhost:6379/0") is True

    fake_pool.ping.assert_awaited_once()
    fake_pool.close.assert_awaited_once()
