from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import check_db_connection

router = APIRouter(tags=["health"])
logger = get_logger(__name__)


@router.get("/health")
async def health_check(response: Response) -> dict[str, object]:
    """Return service liveness and database connectivity status."""
    settings = get_settings()
    db_status = "ok"
    try:
        check_db_connection()
    except Exception as exc:
        logger.warning("Database healthcheck failed: %s", exc)
        db_status = "unavailable"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "ok" if db_status == "ok" else "degraded",
        "database": db_status,
        "service": settings.APP_NAME,
        "environment": settings.APP_ENV,
        "mock_mode": settings.MOCK_MODE,
    }
