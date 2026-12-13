"""Phase 5: meeting capture (bot sessions, participants, capture events, speech events).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

ID = sa.String(26)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "bot_sessions",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "org_id", ID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "meeting_id", ID, sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("provider", sa.String(20), nullable=False, server_default="attendee"),
        sa.Column("external_id", sa.String(100), nullable=True),
        sa.Column("meeting_url", sa.Text, nullable=False),
        sa.Column("normalized_url", sa.String(1000), nullable=False),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("status", sa.String(30), nullable=False, server_default="scheduled"),
        sa.Column("provider_state", sa.String(50), nullable=True),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("join_at", TS, nullable=True),
        sa.Column("bot_name", sa.String(200), nullable=False),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("recording_started_ms", sa.BigInteger, nullable=True),
        sa.Column("recording_fetched_at", TS, nullable=True),
        sa.Column("fetch_attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("create_attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_synced_at", TS, nullable=True),
        sa.Column("ended_at", TS, nullable=True),
        sa.Column(
            "created_by_user_id", ID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_bot_sessions_meeting", "bot_sessions", ["meeting_id"])
    op.create_index("ix_bot_sessions_org_created", "bot_sessions", ["org_id", "created_at"])
    op.create_index(
        "uq_bot_sessions_provider_external",
        "bot_sessions",
        ["provider", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
    )
    # One active bot per meeting link per organization (race-proof; the API checks first).
    op.create_index(
        "uq_bot_sessions_active_url",
        "bot_sessions",
        ["org_id", "normalized_url"],
        unique=True,
        postgresql_where=sa.text("is_active"),
    )

    op.create_table(
        "capture_events",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "bot_session_id",
            ID,
            sa.ForeignKey("bot_sessions.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("source", sa.String(20), nullable=False, server_default="webhook"),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column("idempotency_key", sa.String(100), nullable=True),
        sa.Column("external_bot_id", sa.String(100), nullable=True),
        sa.Column("payload", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("received_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "uq_capture_events_idempotency",
        "capture_events",
        ["idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index("ix_capture_events_bot", "capture_events", ["bot_session_id", "received_at"])

    op.create_table(
        "meeting_participants",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "meeting_id", ID, sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "bot_session_id",
            ID,
            sa.ForeignKey("bot_sessions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("display_name", sa.String(300), nullable=False),
        sa.Column("platform_participant_id", sa.String(200), nullable=False),
        sa.Column("platform_user_id", sa.String(200), nullable=True),
        sa.Column("is_host", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("joined_at", TS, nullable=True),
        sa.Column("left_at", TS, nullable=True),
        sa.Column("speech_events", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint(
            "meeting_id", "platform_participant_id", name="uq_meeting_participant_platform_id"
        ),
    )

    op.create_table(
        "capture_speech_events",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "meeting_id", ID, sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "bot_session_id",
            ID,
            sa.ForeignKey("bot_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "participant_id",
            ID,
            sa.ForeignKey("meeting_participants.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("external_id", sa.String(100), nullable=False),
        sa.Column("platform_participant_id", sa.String(200), nullable=False),
        sa.Column("participant_name", sa.String(300), nullable=False),
        sa.Column("event_type", sa.String(20), nullable=False),
        sa.Column("timestamp_ms", sa.BigInteger, nullable=False),
        sa.Column("offset_s", sa.Float, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("bot_session_id", "external_id", name="uq_speech_event_external"),
    )
    op.create_index(
        "ix_capture_speech_events_meeting", "capture_speech_events", ["meeting_id", "timestamp_ms"]
    )


def downgrade() -> None:
    op.drop_table("capture_speech_events")
    op.drop_table("meeting_participants")
    op.drop_table("capture_events")
    op.drop_table("bot_sessions")
