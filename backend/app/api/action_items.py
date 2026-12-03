from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.session import get_db
from app.models.enums import ActionItemStatus
from app.models.intelligence import ActionItem
from app.models.meeting import Meeting
from app.models.user import User
from app.schemas.insights import ActionItemRead, ActionItemUpdate

router = APIRouter(prefix="/api/action-items", tags=["action-items"])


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
