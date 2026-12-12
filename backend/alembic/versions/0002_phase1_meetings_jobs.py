"""Phase 1: meetings, recordings, transcript versions/segments/words, jobs, job stages.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

ID = sa.String(26)
TS = sa.DateTime(timezone=True)


def _ts(name: str) -> sa.Column:
    return sa.Column(name, TS, nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.create_table(
        "meetings",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "org_id", ID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("team_id", ID, sa.ForeignKey("teams.id", ondelete="SET NULL"), nullable=True),
        sa.Column(
            "owner_user_id", ID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("starts_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("ends_at", TS, nullable=True),
        sa.Column("duration_s", sa.Float, nullable=True),
        sa.Column("platform", sa.String(20), nullable=False, server_default="upload"),
        sa.Column("source", sa.String(20), nullable=False, server_default="upload"),
        sa.Column("visibility", sa.String(20), nullable=False, server_default="team"),
        sa.Column("status", sa.String(20), nullable=False, server_default="uploaded"),
        sa.Column("language", sa.String(10), nullable=False, server_default="en"),
        sa.Column("consent_notice", sa.Text, nullable=True),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("external_ref", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("meta", postgresql.JSONB, nullable=False, server_default="{}"),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("ix_meetings_status", "meetings", ["status"])
    op.create_index("ix_meetings_org_starts", "meetings", ["org_id", "starts_at"])
    op.create_index("ix_meetings_team_starts", "meetings", ["team_id", "starts_at"])

    op.create_table(
        "recordings",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "meeting_id", ID, sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("storage_key", sa.String(500), nullable=False),
        sa.Column("original_filename", sa.String(300), nullable=True),
        sa.Column("mime", sa.String(100), nullable=True),
        sa.Column("size_bytes", sa.BigInteger, nullable=True),
        sa.Column("duration_s", sa.Float, nullable=True),
        sa.Column("sample_rate", sa.Integer, nullable=True),
        sa.Column("channels", sa.Integer, nullable=True),
        sa.Column("channel_index", sa.Integer, nullable=True),
        sa.Column("channel_map", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("vad_regions", postgresql.JSONB, nullable=True),
        sa.Column("checksum_sha256", sa.String(64), nullable=True),
        _ts("created_at"),
    )
    op.create_index("ix_recordings_meeting_kind", "recordings", ["meeting_id", "kind"])

    op.create_table(
        "transcript_versions",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "meeting_id", ID, sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column(
            "parent_id",
            ID,
            sa.ForeignKey("transcript_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("is_current", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("asr_backend", sa.String(50), nullable=True),
        sa.Column("asr_model", sa.String(200), nullable=True),
        sa.Column("config", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("stats", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column(
            "created_by_user_id", ID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("note", sa.String(500), nullable=True),
        _ts("created_at"),
    )
    op.create_index(
        "ix_transcript_versions_meeting", "transcript_versions", ["meeting_id", "created_at"]
    )

    op.create_table(
        "transcript_segments",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "version_id",
            ID,
            sa.ForeignKey("transcript_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("idx", sa.Integer, nullable=False),
        sa.Column("start_s", sa.Float, nullable=False),
        sa.Column("end_s", sa.Float, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("speaker_key", sa.String(50), nullable=True),
        sa.Column("channel", sa.Integer, nullable=True),
        sa.Column("has_overlap", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("confidence", sa.Float, nullable=True),
        sa.UniqueConstraint("version_id", "idx", name="uq_segment_version_idx"),
    )
    op.create_index("ix_segments_version_start", "transcript_segments", ["version_id", "start_s"])

    op.create_table(
        "transcript_words",
        sa.Column("id", sa.BigInteger, sa.Identity(always=False), primary_key=True),
        sa.Column(
            "version_id",
            ID,
            sa.ForeignKey("transcript_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "segment_id",
            ID,
            sa.ForeignKey("transcript_segments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("idx", sa.Integer, nullable=False),
        sa.Column("start_s", sa.Float, nullable=False),
        sa.Column("end_s", sa.Float, nullable=False),
        sa.Column("text", sa.String(200), nullable=False),
        sa.Column("confidence", sa.Float, nullable=True),
        sa.Column("channel", sa.Integer, nullable=True),
    )
    op.create_index("ix_words_version_start", "transcript_words", ["version_id", "start_s"])

    op.create_table(
        "jobs",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "org_id", ID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "meeting_id", ID, sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("kind", sa.String(20), nullable=False, server_default="process"),
        sa.Column("start_stage", sa.String(30), nullable=False, server_default="preprocess"),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("priority", sa.Integer, nullable=False, server_default="100"),
        sa.Column("attempt", sa.Integer, nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer, nullable=False, server_default="3"),
        sa.Column("leased_by", sa.String(100), nullable=True),
        sa.Column("lease_expires_at", TS, nullable=True),
        sa.Column("run_after", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", TS, nullable=True),
        sa.Column("finished_at", TS, nullable=True),
        sa.Column("current_stage", sa.String(30), nullable=True),
        sa.Column("progress", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("params", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column(
            "created_by_user_id", ID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("ix_jobs_queue", "jobs", ["status", "run_after", "priority"])
    op.create_index("ix_jobs_meeting", "jobs", ["meeting_id", "created_at"])

    op.create_table(
        "job_stages",
        sa.Column("id", ID, primary_key=True),
        sa.Column("job_id", ID, sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stage", sa.String(30), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("config_hash", sa.String(64), nullable=True),
        sa.Column("started_at", TS, nullable=True),
        sa.Column("finished_at", TS, nullable=True),
        sa.Column("metrics", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("error", sa.Text, nullable=True),
        _ts("created_at"),
    )
    op.create_index("ix_job_stages_job", "job_stages", ["job_id", "stage"])


def downgrade() -> None:
    for table in (
        "job_stages",
        "jobs",
        "transcript_words",
        "transcript_segments",
        "transcript_versions",
        "recordings",
        "meetings",
    ):
        op.drop_table(table)
