from __future__ import annotations

import hashlib
import json
from typing import Any

from arq import create_pool
from arq.connections import RedisSettings
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.clients.recall import verify_recall_webhook_signature
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.metrics import WEBHOOK_EVENTS_TOTAL
from app.db.session import get_db
from app.schemas.recall import WebhookAckResponse
from app.services.crud import record_webhook_event_if_new

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])
logger = get_logger(__name__)

_MOCK_FALLBACK_SECRET = "whsec_bW9ja19zZWNyZXRfZm9yX3Zpbnhh"


async def enqueue_recall_event(event_id: str, payload: dict[str, Any]) -> None:
    """Enqueue to Arq worker if alive, otherwise process in-process so single-container deploys work."""
    import asyncio

    settings = get_settings()
    try:
        pool = await create_pool(RedisSettings.from_dsn(settings.REDIS_URL))
        try:
            worker_keys = await pool.keys("arq:health-check*")
            if worker_keys:
                await pool.enqueue_job("process_recall_webhook_event", event_id, payload)
                return
        finally:
            await pool.aclose()
    except Exception as exc:
        logger.warning("Redis/Arq check failed (%s); processing event_id=%s inline", exc, event_id)

    from app.workers.worker import process_recall_webhook_event

    asyncio.create_task(process_recall_webhook_event({}, event_id, payload))


@router.post("/recall", response_model=WebhookAckResponse, status_code=status.HTTP_200_OK)
async def recall_webhook_endpoint(
    request: Request,
    db: Session = Depends(get_db),
) -> WebhookAckResponse:
    """Verify Recall webhook signature, dedupe event, enqueue to Redis, and return 200 fast."""
    settings = get_settings()
    raw_body = await request.body()
    headers = dict(request.headers)

    secret = settings.RECALL_WEBHOOK_SECRET or (_MOCK_FALLBACK_SECRET if settings.MOCK_MODE else "")
    if not verify_recall_webhook_signature(raw_body, headers, secret):
        WEBHOOK_EVENTS_TOTAL.labels(
            provider="recall", event_type="unknown", status="unauthorized"
        ).inc()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Recall webhook signature.",
        )

    try:
        payload: dict[str, Any] = json.loads(raw_body.decode("utf-8"))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload.",
        ) from exc

    lowered = {k.lower(): v for k, v in headers.items()}
    event_id = (
        lowered.get("webhook-id") or lowered.get("svix-id") or hashlib.sha256(raw_body).hexdigest()
    )
    event_type = str(payload.get("event", "unknown"))

    _, is_new = record_webhook_event_if_new(
        db,
        provider="recall",
        event_id=event_id,
        event_type=event_type,
        payload=payload,
    )
    if not is_new:
        WEBHOOK_EVENTS_TOTAL.labels(
            provider="recall", event_type=event_type, status="duplicate"
        ).inc()
        return WebhookAckResponse(status="accepted", event_id=event_id, duplicate=True)

    try:
        await enqueue_recall_event(event_id, payload)
    except Exception as exc:
        logger.warning("Failed to enqueue Recall event_id=%s to Redis: %s", event_id, exc)

    WEBHOOK_EVENTS_TOTAL.labels(provider="recall", event_type=event_type, status="accepted").inc()
    return WebhookAckResponse(status="accepted", event_id=event_id, duplicate=False)
