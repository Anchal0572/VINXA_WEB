from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.action_items import router as action_items_router
from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.browser_capture import router as browser_capture_router
from app.api.chat import router as chat_router
from app.api.commitments import router as commitments_router
from app.api.emails import router as emails_router
from app.api.features import router as features_router
from app.api.health import router as health_router
from app.api.live_assist import router as live_assist_router
from app.api.meetings import router as meetings_router
from app.api.webhooks import router as webhooks_router
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import CSRFMiddleware, RateLimitMiddleware, RequestIDMiddleware

settings = get_settings()
configure_logging(settings.LOG_LEVEL)
logger = get_logger(__name__)


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    app = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        description="VINXA AI Meeting Notes Platform API",
    )

    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(CSRFMiddleware)
    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID", "Authorization"],
        expose_headers=["X-CSRF-Token"],
    )

    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(admin_router)
    app.include_router(auth_router)
    app.include_router(meetings_router)
    app.include_router(browser_capture_router)
    app.include_router(live_assist_router)
    app.include_router(action_items_router)
    app.include_router(chat_router)
    app.include_router(commitments_router)
    app.include_router(emails_router)
    app.include_router(features_router)
    app.include_router(webhooks_router)

    logger.info("FastAPI application initialized (mock_mode=%s)", settings.MOCK_MODE)
    return app


app = create_app()
