"""Phase 13 features: multilingual prefs, meeting health jsonb, PII redaction.

Revision ID: 0006_phase13_features
Revises: 0005_commitment_tracker
Create Date: 2026-12-03 00:53:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0006_phase13_features"
down_revision: str | None = "0005_commitment_tracker"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add user language/PII preferences, meetings.health/PII overrides, and encrypted text."""
    op.add_column(
        "users",
        sa.Column("output_language", sa.String(length=32), nullable=False, server_default="en"),
    )
    op.add_column(
        "users",
        sa.Column(
            "pii_redaction_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "pii_keep_original",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "meetings",
        sa.Column("health", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "meetings",
        sa.Column("pii_redaction_enabled", sa.Boolean(), nullable=True),
    )
    op.add_column(
        "meetings",
        sa.Column("pii_keep_original", sa.Boolean(), nullable=True),
    )
    op.add_column(
        "transcript_segments",
        sa.Column("encrypted_original_text", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    """Remove Phase 13 columns."""
    op.drop_column("transcript_segments", "encrypted_original_text")
    op.drop_column("meetings", "pii_keep_original")
    op.drop_column("meetings", "pii_redaction_enabled")
    op.drop_column("meetings", "health")
    op.drop_column("users", "pii_keep_original")
    op.drop_column("users", "pii_redaction_enabled")
    op.drop_column("users", "output_language")
