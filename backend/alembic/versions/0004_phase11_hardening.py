"""Phase 11 hardening: job_runs DLQ table and missing performance indexes.

Revision ID: 0004_phase11_hardening
Revises: 0003_phase9_differentiators
Create Date: 2026-12-01 19:52:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0004_phase11_hardening"
down_revision: str | None = "0003_phase9_differentiators"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create job_runs DLQ table and add missing composite indexes."""
    op.create_table(
        "job_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("job_name", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column(
            "meeting_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("meetings.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_job_runs_idempotency_key"),
    )
    op.create_index("ix_job_runs_status_created", "job_runs", ["status", "created_at"])
    op.create_index("ix_job_runs_meeting_id", "job_runs", ["meeting_id"])

    # Missing composite indexes for per-user isolation & hot query paths
    op.create_index("ix_meetings_owner_created", "meetings", ["owner_id", "created_at"])
    op.create_index("ix_action_items_meeting_status", "action_items", ["meeting_id", "status"])
    op.create_index("ix_action_items_status_due", "action_items", ["status", "due_date"])
    op.create_index("ix_chat_sessions_user_updated", "chat_sessions", ["user_id", "updated_at"])
    op.create_index(
        "ix_chat_messages_session_created", "chat_messages", ["session_id", "created_at"]
    )
    op.create_index("ix_email_logs_meeting_created", "email_logs", ["meeting_id", "created_at"])


def downgrade() -> None:
    """Drop Phase 11 indexes and job_runs table."""
    op.drop_index("ix_email_logs_meeting_created", table_name="email_logs")
    op.drop_index("ix_chat_messages_session_created", table_name="chat_messages")
    op.drop_index("ix_chat_sessions_user_updated", table_name="chat_sessions")
    op.drop_index("ix_action_items_status_due", table_name="action_items")
    op.drop_index("ix_action_items_meeting_status", table_name="action_items")
    op.drop_index("ix_meetings_owner_created", table_name="meetings")
    op.drop_index("ix_job_runs_meeting_id", table_name="job_runs")
    op.drop_index("ix_job_runs_status_created", table_name="job_runs")
    op.drop_table("job_runs")
