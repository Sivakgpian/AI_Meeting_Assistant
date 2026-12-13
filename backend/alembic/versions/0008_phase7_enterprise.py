"""Phase 7: API keys, share links, retention, calendar connections, usage.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-13

Retention needs no column: `organizations.settings.retention_days` exists since 0001.
Usage is computed from jobs, job_stages, meetings, recordings and meeting_intelligence.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

ID = sa.String(26)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "api_keys",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "org_id", ID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("user_id", ID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("prefix", sa.String(16), nullable=False, unique=True),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("scope", sa.String(10), nullable=False, server_default="read"),
        sa.Column("last_used_at", TS, nullable=True),
        sa.Column("last_used_ip", sa.String(64), nullable=True),
        sa.Column("expires_at", TS, nullable=True),
        sa.Column("revoked_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_api_keys_user", "api_keys", ["user_id", "revoked_at"])

    op.create_table(
        "share_links",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "org_id", ID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "meeting_id", ID, sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "created_by_user_id",
            ID,
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("include_transcript", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("include_notes", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("include_audio", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("revoked_at", TS, nullable=True),
        sa.Column("view_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_viewed_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_share_links_meeting", "share_links", ["meeting_id", "created_at"])

    op.create_table(
        "calendar_connections",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "org_id", ID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("user_id", ID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False, server_default="ics"),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("url_encrypted", sa.Text, nullable=False),
        sa.Column("url_host", sa.String(255), nullable=False, server_default=""),
        sa.Column("auto_join", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column(
            "default_team_id", ID, sa.ForeignKey("teams.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("last_synced_at", TS, nullable=True),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_calendar_connections_user", "calendar_connections", ["user_id"])

    op.create_table(
        "calendar_events",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "connection_id",
            ID,
            sa.ForeignKey("calendar_connections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "org_id", ID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("uid", sa.String(500), nullable=False),
        sa.Column("recurrence_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("starts_at", TS, nullable=False),
        sa.Column("ends_at", TS, nullable=False),
        sa.Column("meeting_url", sa.Text, nullable=True),
        sa.Column("platform", sa.String(20), nullable=True),
        sa.Column("bot_session_id", ID, nullable=True),
        sa.Column(
            "meeting_id", ID, sa.ForeignKey("meetings.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("status", sa.String(20), nullable=False, server_default="upcoming"),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("connection_id", "uid", "recurrence_id", name="uq_calendar_event_occ"),
    )
    op.create_index("ix_calendar_events_org_starts", "calendar_events", ["org_id", "starts_at"])
    op.create_index(
        "ix_calendar_events_url_start", "calendar_events", ["org_id", "meeting_url", "starts_at"]
    )


def downgrade() -> None:
    op.drop_table("calendar_events")
    op.drop_table("calendar_connections")
    op.drop_table("share_links")
    op.drop_table("api_keys")
