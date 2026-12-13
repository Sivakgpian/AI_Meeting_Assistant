"""Glossary terms for transcript correction and term-accuracy benchmarks.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

ID = sa.String(26)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "glossary_terms",
        sa.Column("id", ID, primary_key=True),
        sa.Column(
            "org_id", ID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("team_id", ID, sa.ForeignKey("teams.id", ondelete="CASCADE"), nullable=True),
        sa.Column("term", sa.String(200), nullable=False),
        sa.Column("aliases", postgresql.JSONB, nullable=False, server_default="[]"),
        sa.Column("case_sensitive", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column(
            "created_by_user_id",
            ID,
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_glossary_terms_org_team", "glossary_terms", ["org_id", "team_id"])
    # One spelling per scope (organisation-wide when team_id is NULL), case-insensitive.
    op.create_index(
        "uq_glossary_terms_scope_term",
        "glossary_terms",
        ["org_id", sa.text("coalesce(team_id, '')"), sa.text("lower(term)")],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_glossary_terms_scope_term", table_name="glossary_terms")
    op.drop_index("ix_glossary_terms_org_team", table_name="glossary_terms")
    op.drop_table("glossary_terms")
