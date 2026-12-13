"""Phase 2: meeting_speakers.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

ID = sa.String(26)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "meeting_speakers",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "meeting_id", ID, sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("key", sa.String(50), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("user_id", ID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source", sa.String(20), nullable=False, server_default="diarization"),
        sa.Column("confidence", sa.Float, nullable=True),
        sa.Column("color_index", sa.Integer, nullable=False, server_default="0"),
        sa.Column("order_index", sa.Integer, nullable=False, server_default="0"),
        sa.Column("talk_time_s", sa.Float, nullable=False, server_default="0"),
        sa.Column("word_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("segment_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column(
            "merged_into_id",
            ID,
            sa.ForeignKey("meeting_speakers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("meeting_id", "key", name="uq_meeting_speaker_key"),
    )
    op.create_index("ix_meeting_speakers_meeting", "meeting_speakers", ["meeting_id"])


def downgrade() -> None:
    op.drop_table("meeting_speakers")
