"""Add meeting_stats to meetings and overlap_type to overlap_groups.

Revision ID: 0002_phase4_transcript_fields
Revises: 0001_initial_schema
Create Date: 2026-11-30 18:12:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002_phase4_transcript_fields"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add meeting_stats and overlap_type columns."""
    op.add_column(
        "meetings",
        sa.Column("meeting_stats", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "overlap_groups",
        sa.Column("overlap_type", sa.String(length=32), nullable=True),
    )


def downgrade() -> None:
    """Remove meeting_stats and overlap_type columns."""
    op.drop_column("overlap_groups", "overlap_type")
    op.drop_column("meetings", "meeting_stats")
