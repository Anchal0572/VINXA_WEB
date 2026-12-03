"""Add commitments table for Commitment Tracker.

Revision ID: 0005_commitment_tracker
Revises: 0004_phase11_hardening
Create Date: 2026-12-02 21:05:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0005_commitment_tracker"
down_revision: str | None = "0004_phase11_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create commitments table and indexes."""
    commitment_status_enum = postgresql.ENUM(
        "open",
        "done",
        "overdue",
        "unclear",
        name="commitment_status",
        create_type=False,
    )
    op.execute(
        "DO $$ BEGIN "
        "CREATE TYPE commitment_status AS ENUM ('open', 'done', 'overdue', 'unclear'); "
        "EXCEPTION WHEN duplicate_object THEN NULL; "
        "END $$;"
    )

    op.create_table(
        "commitments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "meeting_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("meetings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "speaker_participant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("participants.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("owner_name", sa.String(length=255), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column(
            "source_segment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("transcript_segments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("promised_at_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column(
            "status",
            commitment_status_enum,
            nullable=False,
            server_default="open",
        ),
        sa.Column(
            "resolved_in_meeting_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("meetings.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "resolved_segment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("transcript_segments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "action_item_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("action_items.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.8"),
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
    )
    op.create_index("ix_commitments_meeting_id", "commitments", ["meeting_id"])
    op.create_index("ix_commitments_meeting_status", "commitments", ["meeting_id", "status"])
    op.create_index("ix_commitments_status_due", "commitments", ["status", "due_date"])
    op.create_index("ix_commitments_owner_name", "commitments", ["owner_name"])


def downgrade() -> None:
    """Drop commitments table and enum."""
    op.drop_index("ix_commitments_owner_name", table_name="commitments")
    op.drop_index("ix_commitments_status_due", table_name="commitments")
    op.drop_index("ix_commitments_meeting_status", table_name="commitments")
    op.drop_index("ix_commitments_meeting_id", table_name="commitments")
    op.drop_table("commitments")
    op.execute("DROP TYPE IF EXISTS commitment_status")
