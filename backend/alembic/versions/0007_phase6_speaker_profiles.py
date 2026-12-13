"""Phase 6: speaker profiles, consent, voice embeddings (pgvector).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

ID = sa.String(26)
TS = sa.DateTime(timezone=True)
# WeSpeaker ResNet34 bundled with pyannote/speaker-diarization-community-1 (256-d x-vectors).
# Keep in sync with meetmind.speakers.embedding.EMBEDDING_DIM.
DIM = 256


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "speaker_profiles",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "org_id", ID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("user_id", ID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("consent_given_at", TS, nullable=True),
        sa.Column("consent_text", sa.Text, nullable=True),
        sa.Column("consent_version", sa.String(40), nullable=True),
        sa.Column("retention_until", TS, nullable=True),
        sa.Column("embedding_model", sa.String(200), nullable=True),
        sa.Column("sample_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("org_id", "user_id", name="uq_speaker_profiles_org_user"),
    )
    op.create_index("ix_speaker_profiles_retention", "speaker_profiles", ["retention_until"])

    op.create_table(
        "speaker_embeddings",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "profile_id",
            ID,
            sa.ForeignKey("speaker_profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "org_id", ID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("embedding", Vector(DIM), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        # A confirmed sample derives from a meeting: deleting the meeting deletes the sample.
        sa.Column(
            "meeting_id", ID, sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=True
        ),
        sa.Column("speaker_key", sa.String(50), nullable=True),
        sa.Column("duration_s", sa.Float, nullable=False, server_default="0"),
        sa.Column("embedding_model", sa.String(200), nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_speaker_embeddings_profile", "speaker_embeddings", ["profile_id"])
    op.execute(
        "CREATE INDEX ix_speaker_embeddings_hnsw ON speaker_embeddings "
        "USING hnsw (embedding vector_cosine_ops)"
    )

    op.create_table(
        "meeting_speaker_embeddings",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "meeting_id", ID, sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("speaker_key", sa.String(50), nullable=False),
        sa.Column("embedding", Vector(DIM), nullable=False),
        sa.Column("segment_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("duration_s", sa.Float, nullable=False, server_default="0"),
        sa.Column("embedding_model", sa.String(200), nullable=False),
        sa.Column(
            "match_profile_id",
            ID,
            sa.ForeignKey("speaker_profiles.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("match_score", sa.Float, nullable=True),
        sa.Column(
            "rejected_profile_ids",
            postgresql.JSONB,
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("meeting_id", "speaker_key", name="uq_meeting_speaker_embedding_key"),
    )
    op.create_index(
        "ix_meeting_speaker_embeddings_created", "meeting_speaker_embeddings", ["created_at"]
    )


def downgrade() -> None:
    op.drop_table("meeting_speaker_embeddings")
    op.drop_table("speaker_embeddings")
    op.drop_table("speaker_profiles")
