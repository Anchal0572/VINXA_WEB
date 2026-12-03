from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any

from arq import create_pool, cron
from arq.connections import RedisSettings
from sqlalchemy import func, select

from app.clients.recall import get_recall_client
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger, meeting_id_ctx
from app.core.metrics import JOB_DURATION_SECONDS, QUEUE_DEPTH
from app.db.session import SessionLocal
from app.models.communication import JobRun
from app.models.meeting import Meeting, TranscriptSegment
from app.services.commitments import (
    evaluate_commitments_followup,
    extract_commitments_for_meeting,
    mark_overdue_commitments,
)
from app.services.crud import get_meeting_by_recall_bot_id
from app.services.insights import generate_meeting_insights
from app.services.live_assist import answer_live_question, generate_live_catchup
from app.services.mailer import generate_followup_drafts
from app.services.rag.indexer import index_meeting
from app.services.recall_events import (
    process_recall_event_payload,
    recover_partial_transcript_from_recall,
)
from app.services.reminders import send_due_action_item_reminders

settings = get_settings()
configure_logging(settings.LOG_LEVEL)
logger = get_logger(__name__)


def _refresh_queue_depth() -> None:
    try:
        with SessionLocal() as db:
            depth = db.scalar(
                select(func.count(JobRun.id)).where(JobRun.status.in_(["queued", "running"]))
            )
            QUEUE_DEPTH.set(float(depth or 0))
    except Exception:
        pass


def _begin_job_run(
    job_name: str,
    idempotency_key: str,
    payload: dict[str, Any] | None = None,
    meeting_id: uuid.UUID | None = None,
) -> tuple[uuid.UUID | None, bool]:
    """Create or resume a JobRun row; returns (job_run_id, should_skip)."""
    with SessionLocal() as db:
        row = db.scalar(select(JobRun).where(JobRun.idempotency_key == idempotency_key))
        if row is not None and row.status == "succeeded":
            return row.id, True
        if row is None:
            row = JobRun(
                job_name=job_name,
                idempotency_key=idempotency_key,
                meeting_id=meeting_id,
                payload=payload or {},
                status="running",
                attempts=1,
                started_at=datetime.now(UTC),
            )
            db.add(row)
        else:
            row.status = "running"
            row.attempts += 1
            row.started_at = datetime.now(UTC)
            row.last_error = None
        db.commit()
        db.refresh(row)
        return row.id, False


def _finish_job_run(job_run_id: uuid.UUID | None, error: str | None = None) -> None:
    if job_run_id is None:
        return
    with SessionLocal() as db:
        row = db.get(JobRun, job_run_id)
        if row is None:
            return
        row.finished_at = datetime.now(UTC)
        if error is None:
            row.status = "succeeded"
            row.last_error = None
        else:
            row.last_error = error[:2000]
            if row.attempts >= row.max_attempts:
                row.status = "dead_letter"
            else:
                row.status = "failed"
        db.commit()
    _refresh_queue_depth()


async def ping_task(_ctx: dict[str, Any]) -> str:
    """Minimal placeholder task to verify worker execution."""
    return "pong"


async def process_recall_webhook_event(
    _ctx: dict[str, Any],
    event_id: str,
    payload: dict[str, Any],
) -> None:
    """Process a queued Recall.ai webhook event idempotently with DLQ tracking."""
    started = time.monotonic()
    idempotency_key = f"recall_webhook:{event_id}"
    job_run_id, should_skip = _begin_job_run(
        "process_recall_webhook_event",
        idempotency_key,
        payload={"event_id": event_id, "payload": payload},
    )
    if should_skip:
        logger.info("Skipping already-succeeded job for event_id=%s", event_id)
        return

    mtg_token = meeting_id_ctx.set("-")
    try:
        with SessionLocal() as db:
            process_recall_event_payload(db, event_id=event_id, payload=payload)
            event_type = str(payload.get("event", ""))
            bot_id = payload.get("data", {}).get("bot", {}).get("id")
            if bot_id:
                meeting = get_meeting_by_recall_bot_id(db, str(bot_id))
                if meeting is not None:
                    meeting_id_ctx.set(str(meeting.id))
                    if job_run_id is not None:
                        jr = db.get(JobRun, job_run_id)
                        if jr is not None and jr.meeting_id is None:
                            jr.meeting_id = meeting.id
                            db.commit()
                    if event_type == "participant_events.chat_message":
                        chat_data = payload.get("data", {}).get("data", {})
                        msg_text = str((chat_data.get("data") or {}).get("text") or "").strip()
                        if msg_text.lower().startswith("@vinxa"):
                            cmd = msg_text[6:].strip()
                            recall = get_recall_client()
                            if cmd.lower() in {"", "catchup", "catch me up"}:
                                from app.models.user import User

                                owner = db.get(User, meeting.owner_id)
                                if owner is not None:
                                    cu = await generate_live_catchup(db, meeting, owner)
                                    reply = "Catch-up: " + " | ".join(cu.bullets[:3])
                                    await recall.send_chat_message(str(bot_id), reply)
                            else:
                                ans = await answer_live_question(db, meeting, cmd)
                                await recall.send_chat_message(str(bot_id), ans.answer[:500])
                    if event_type in {"bot.done", "transcript.done"}:
                        seg_count = db.scalar(
                            select(func.count(TranscriptSegment.id)).where(
                                TranscriptSegment.meeting_id == meeting.id
                            )
                        )
                        if (seg_count or 0) == 0:
                            await recover_partial_transcript_from_recall(
                                db, meeting, get_recall_client()
                            )
                        await generate_meeting_insights(db, meeting)
                        await index_meeting(db, meeting)
                        await extract_commitments_for_meeting(db, meeting)
                        await evaluate_commitments_followup(db, meeting)
                        await generate_followup_drafts(
                            db,
                            meeting,
                            auto_send_after_meeting=not get_settings().MOCK_MODE,
                        )
        _finish_job_run(job_run_id)
        JOB_DURATION_SECONDS.labels(
            job_name="process_recall_webhook_event", status="succeeded"
        ).observe(time.monotonic() - started)
    except Exception as exc:
        _finish_job_run(job_run_id, error=str(exc))
        JOB_DURATION_SECONDS.labels(
            job_name="process_recall_webhook_event", status="failed"
        ).observe(time.monotonic() - started)
        raise
    finally:
        meeting_id_ctx.reset(mtg_token)


async def generate_meeting_insights_job(_ctx: dict[str, Any], meeting_id: str) -> None:
    """Worker job to generate summary and action items for a processed meeting."""
    started = time.monotonic()
    uid = uuid.UUID(meeting_id)
    job_run_id, should_skip = _begin_job_run(
        "generate_meeting_insights_job",
        f"insights:{meeting_id}",
        payload={"meeting_id": meeting_id},
        meeting_id=uid,
    )
    if should_skip:
        return
    mtg_token = meeting_id_ctx.set(meeting_id)
    try:
        with SessionLocal() as db:
            meeting = db.get(Meeting, uid)
            if meeting is None:
                logger.warning("Insights job skipped; meeting_id=%s not found", meeting_id)
                _finish_job_run(job_run_id)
                return
            await generate_meeting_insights(db, meeting)
        _finish_job_run(job_run_id)
        JOB_DURATION_SECONDS.labels(
            job_name="generate_meeting_insights_job", status="succeeded"
        ).observe(time.monotonic() - started)
    except Exception as exc:
        _finish_job_run(job_run_id, error=str(exc))
        JOB_DURATION_SECONDS.labels(
            job_name="generate_meeting_insights_job", status="failed"
        ).observe(time.monotonic() - started)
        raise
    finally:
        meeting_id_ctx.reset(mtg_token)


async def index_meeting_job(_ctx: dict[str, Any], meeting_id: str) -> None:
    """Worker job to chunk and embed a meeting into pgvector."""
    started = time.monotonic()
    uid = uuid.UUID(meeting_id)
    job_run_id, should_skip = _begin_job_run(
        "index_meeting_job",
        f"index:{meeting_id}",
        payload={"meeting_id": meeting_id},
        meeting_id=uid,
    )
    if should_skip:
        return
    mtg_token = meeting_id_ctx.set(meeting_id)
    try:
        with SessionLocal() as db:
            meeting = db.get(Meeting, uid)
            if meeting is None:
                logger.warning("Index job skipped; meeting_id=%s not found", meeting_id)
                _finish_job_run(job_run_id)
                return
            await index_meeting(db, meeting)
        _finish_job_run(job_run_id)
        JOB_DURATION_SECONDS.labels(job_name="index_meeting_job", status="succeeded").observe(
            time.monotonic() - started
        )
    except Exception as exc:
        _finish_job_run(job_run_id, error=str(exc))
        JOB_DURATION_SECONDS.labels(job_name="index_meeting_job", status="failed").observe(
            time.monotonic() - started
        )
        raise
    finally:
        meeting_id_ctx.reset(mtg_token)


async def send_due_reminders_job(_ctx: dict[str, Any]) -> int:
    """Scheduled daily job to send action item due-date reminders."""
    with SessionLocal() as db:
        return await send_due_action_item_reminders(db)


async def mark_overdue_commitments_job(_ctx: dict[str, Any]) -> int:
    """Scheduled job to mark open commitments past their due_date as overdue."""
    with SessionLocal() as db:
        return mark_overdue_commitments(db)


async def on_startup(ctx: dict[str, Any]) -> None:
    """Verify Redis connectivity on worker startup and log readiness."""
    redis = ctx.get("redis")
    if redis is not None:
        await redis.ping()
    _refresh_queue_depth()
    logger.info("worker ready")


async def on_shutdown(_ctx: dict[str, Any]) -> None:
    """Log worker shutdown."""
    logger.info("worker shutting down")


class WorkerSettings:
    """Arq worker configuration with explicit timeouts and retries."""

    functions = [
        ping_task,
        process_recall_webhook_event,
        generate_meeting_insights_job,
        index_meeting_job,
        send_due_reminders_job,
        mark_overdue_commitments_job,
    ]
    cron_jobs = [
        cron("app.workers.worker.send_due_reminders_job", hour=9, minute=0),
        cron("app.workers.worker.mark_overdue_commitments_job", hour=0, minute=15),
    ]
    on_startup = on_startup
    on_shutdown = on_shutdown
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)
    job_timeout = 300
    max_tries = 3


async def check_redis_connection(redis_url: str | None = None) -> bool:
    """Connect to Redis and ping it to verify readiness."""
    url = redis_url or settings.REDIS_URL
    pool = await create_pool(RedisSettings.from_dsn(url))
    try:
        pong = await pool.ping()
        return bool(pong)
    finally:
        await pool.close()
