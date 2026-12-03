from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Boolean, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.communication import ChatSession
    from app.models.meeting import Meeting


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Registered team member account."""

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    output_language: Mapped[str] = mapped_column(String(32), default="en", nullable=False)
    pii_redaction_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    pii_keep_original: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    meetings: Mapped[list[Meeting]] = relationship(
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    chat_sessions: Mapped[list[ChatSession]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
