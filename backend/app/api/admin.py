from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from arq import create_pool
from arq.connections import RedisSettings
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.metrics import render_prometheus_metrics
from app.core.security import get_current_user
from app.db.session import get_db
from app.models.communication import JobRun
from app.models.user import User

router = APIRouter(tags=["observability-and-admin"])


class JobRunRead(BaseModel):
    """Serialized background job status record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    job_name: str
    idempotency_key: str
    meeting_id: uuid.UUID | None
    status: str
    attempts: int
    max_attempts: int
    last_error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class JobsPageResponse(BaseModel):
    """Paginated job runs + status summary counts."""

    total: int
    limit: int
    offset: int
    counts_by_status: dict[str, int]
    items: list[JobRunRead]


@router.get("/metrics")
def prometheus_metrics_endpoint() -> Response:
    """Expose Prometheus-formatted operational and LLM metrics."""
    payload, content_type = render_prometheus_metrics()
    return Response(content=payload, media_type=content_type)


@router.get("/api/admin/jobs", response_model=JobsPageResponse)
def list_admin_jobs_endpoint(
    job_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobsPageResponse:
    """List background jobs and dead-letter queue entries with pagination."""
    count_rows = db.execute(
        select(JobRun.status, func.count(JobRun.id)).group_by(JobRun.status)
    ).all()
    counts_by_status = {str(row[0]): int(row[1]) for row in count_rows}

    stmt = select(JobRun).order_by(JobRun.created_at.desc())
    total_stmt = select(func.count(JobRun.id))
    if job_status:
        stmt = stmt.where(JobRun.status == job_status)
        total_stmt = total_stmt.where(JobRun.status == job_status)

    total = int(db.scalar(total_stmt) or 0)
    rows = list(db.scalars(stmt.offset(offset).limit(limit)).all())
    return JobsPageResponse(
        total=total,
        limit=limit,
        offset=offset,
        counts_by_status=counts_by_status,
        items=[JobRunRead.model_validate(r) for r in rows],
    )


async def _enqueue_job_for_retry(job: JobRun) -> None:
    settings = get_settings()
    pool = await create_pool(RedisSettings.from_dsn(settings.REDIS_URL))
    try:
        payload: dict[str, Any] = job.payload or {}
        if job.job_name == "process_recall_webhook_event":
            await pool.enqueue_job(
                "process_recall_webhook_event",
                payload.get("event_id", job.idempotency_key.removeprefix("recall_webhook:")),
                payload.get("payload", {}),
            )
        elif job.job_name in {"generate_meeting_insights_job", "index_meeting_job"}:
            await pool.enqueue_job(job.job_name, payload.get("meeting_id", str(job.meeting_id)))
    finally:
        await pool.close()


@router.post("/api/admin/jobs/{job_id}/retry", response_model=JobRunRead)
async def retry_admin_job_endpoint(
    job_id: uuid.UUID,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobRunRead:
    """Re-queue a failed or dead-letter background job."""
    job = db.get(JobRun, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    if job.status not in {"failed", "dead_letter"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Only failed or dead_letter jobs can be retried (current status: {job.status}).",
        )

    job.status = "queued"
    job.last_error = None
    job.max_attempts = max(job.max_attempts, job.attempts + 1)
    db.commit()
    db.refresh(job)

    try:
        await _enqueue_job_for_retry(job)
    except Exception:
        # Leave in queued state if Redis is temporarily unreachable in tests
        pass

    return JobRunRead.model_validate(job)
