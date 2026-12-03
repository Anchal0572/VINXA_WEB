from __future__ import annotations

import uuid
from typing import Literal
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import get_current_user
from app.db.session import get_db
from app.models.enums import ActionItemStatus
from app.models.intelligence import ActionItem
from app.models.meeting import Meeting
from app.models.user import User
from app.schemas.insights import ActionItemRead, ActionItemUpdate

router = APIRouter(prefix="/api/action-items", tags=["action-items"])


def _validate_webhook_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Webhook URL must use https:// with a valid hostname.")
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.startswith("169.254."):
        raise ValueError("Private or loopback webhook URLs are not allowed.")
    return url.strip()


@router.get("", response_model=list[ActionItemRead])
def list_action_items_endpoint(
    owner: str | None = Query(default=None, description="Use 'me' or a name substring"),
    item_status: ActionItemStatus | None = Query(default=None, alias="status"),
    meeting_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ActionItemRead]:
    """List action items scoped to the current user's meetings with pagination."""
    stmt = (
        select(ActionItem)
        .join(Meeting, Meeting.id == ActionItem.meeting_id)
        .where(Meeting.owner_id == current_user.id)
        .order_by(ActionItem.created_at.desc())
    )
    if item_status is not None:
        stmt = stmt.where(ActionItem.status == item_status)
    if meeting_id is not None:
        stmt = stmt.where(ActionItem.meeting_id == meeting_id)
    if owner is not None:
        if owner.lower() == "me":
            stmt = stmt.where(ActionItem.owner_name.ilike(f"%{current_user.name}%"))
        else:
            stmt = stmt.where(ActionItem.owner_name.ilike(f"%{owner}%"))

    rows = list(db.scalars(stmt.offset(offset).limit(limit)).all())
    return [ActionItemRead.model_validate(r) for r in rows]


@router.patch("/{action_item_id}", response_model=ActionItemRead)
def update_action_item_endpoint(
    action_item_id: uuid.UUID,
    payload: ActionItemUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ActionItemRead:
    """Update an action item owned by the current user."""
    item = db.scalar(
        select(ActionItem)
        .join(Meeting, Meeting.id == ActionItem.meeting_id)
        .where(ActionItem.id == action_item_id, Meeting.owner_id == current_user.id)
    )
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Action item not found.")

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(item, field, value)

    db.commit()
    db.refresh(item)
    return ActionItemRead.model_validate(item)


class ActionItemWebhookRequest(BaseModel):
    """Export action items to Jira, Azure DevOps, or a custom webhook."""

    webhook_url: str
    target: Literal["jira", "azure_devops", "custom"] = "jira"
    meeting_id: uuid.UUID | None = None
    action_item_ids: list[uuid.UUID] | None = None


@router.post("/webhook")
async def export_action_items_webhook_endpoint(
    payload: ActionItemWebhookRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Send selected or open action items to Jira, Azure DevOps, or a custom webhook."""
    try:
        _validate_webhook_url(payload.webhook_url)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    stmt = (
        select(ActionItem)
        .join(Meeting, Meeting.id == ActionItem.meeting_id)
        .where(Meeting.owner_id == current_user.id)
    )
    if payload.meeting_id is not None:
        stmt = stmt.where(ActionItem.meeting_id == payload.meeting_id)
    if payload.action_item_ids:
        stmt = stmt.where(ActionItem.id.in_(payload.action_item_ids))
    else:
        stmt = stmt.where(ActionItem.status == ActionItemStatus.OPEN)

    items = list(db.scalars(stmt.limit(50)).all())
    if not items:
        return {"sent_count": 0, "failed_count": 0, "target": payload.target, "status": "no_items"}

    settings = get_settings()
    sent = 0
    failed = 0

    for item in items:
        if payload.target == "jira":
            body: object = {
                "fields": {
                    "summary": item.description[:200],
                    "description": f"Owner: {item.owner_name} | Priority: {item.priority} | Due: {item.due_date or 'N/A'}",
                    "labels": ["vinxa", "meeting-action-item"],
                }
            }
        elif payload.target == "azure_devops":
            body = [
                {"op": "add", "path": "/fields/System.Title", "value": item.description[:200]},
                {
                    "op": "add",
                    "path": "/fields/System.Description",
                    "value": f"Owner: {item.owner_name} | Priority: {item.priority} | Due: {item.due_date or 'N/A'}",
                },
            ]
        else:
            body = {
                "event": "vinxa.action_item",
                "id": str(item.id),
                "owner_name": item.owner_name,
                "description": item.description,
                "priority": item.priority,
                "due_date": item.due_date.isoformat() if item.due_date else None,
            }

        if settings.MOCK_MODE:
            sent += 1
            continue

        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(payload.webhook_url, json=body)
                resp.raise_for_status()
            sent += 1
        except Exception:
            failed += 1

    return {
        "sent_count": sent,
        "failed_count": failed,
        "target": payload.target,
        "status": "sent" if failed == 0 else "partial",
    }
