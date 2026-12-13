"""Phase 3: meeting_intelligence, action_items.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

ID = sa.String(26)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "meeting_intelligence",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "meeting_id", ID, sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "version_id",
            ID,
            sa.ForeignKey("transcript_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("is_current", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(20), nullable=False, server_default="ok"),
        sa.Column("provider", sa.String(30), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("prompt_version", sa.String(40), nullable=False),
        sa.Column("payload", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("tokens_in", sa.Integer, nullable=False, server_default="0"),
        sa.Column("tokens_out", sa.Integer, nullable=False, server_default="0"),
        sa.Column("llm_calls", sa.Integer, nullable=False, server_default="0"),
        sa.Column("chunks", sa.Integer, nullable=False, server_default="1"),
        sa.Column("duration_s", sa.Float, nullable=False, server_default="0"),
        sa.Column("verified_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("unverified_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "ix_meeting_intelligence_meeting", "meeting_intelligence", ["meeting_id", "created_at"]
    )
    op.create_table(
        "action_items",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "org_id", ID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "meeting_id", ID, sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "intelligence_id",
            ID,
            sa.ForeignKey("meeting_intelligence.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("idx", sa.Integer, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("owner_name", sa.String(200), nullable=True),
        sa.Column(
            "owner_speaker_id",
            ID,
            sa.ForeignKey("meeting_speakers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "owner_user_id", ID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("due_text", sa.String(200), nullable=True),
        sa.Column("due_date", sa.Date, nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("evidence_quote", sa.Text, nullable=True),
        sa.Column("evidence_start_s", sa.Float, nullable=True),
        sa.Column("evidence_end_s", sa.Float, nullable=True),
        sa.Column("verified", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_action_items_meeting", "action_items", ["meeting_id", "idx"])
    op.create_index("ix_action_items_org_status", "action_items", ["org_id", "status"])
    op.create_index("ix_action_items_owner", "action_items", ["owner_user_id", "status"])
    op.create_index("ix_action_items_status", "action_items", ["status"])


def downgrade() -> None:
    op.drop_table("action_items")
    op.drop_table("meeting_intelligence")
