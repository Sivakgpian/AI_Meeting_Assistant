"""Phase 4: full-text search.

- `transcript_segments.search_tsv`: stored generated tsvector (english) over the segment text,
  GIN-indexed. Generated columns follow every insert (ASR, alignment, user edits) without code.
- `meetings.search_notes`: plain-text rendering of the current meeting notes, written by
  `meetmind.search.documents.refresh_meeting_search` when notes are persisted, action items are
  edited, and in the index stage.
- `meetings.search_tsv`: stored generated tsvector over title (weight A) + notes (weight B),
  GIN-indexed. Title edits re-index automatically.
- Partial index on current transcript versions so "search only current versions" is an index
  lookup.

The columns are deliberately not mapped on the ORM models: search code addresses them through
Core constructs (`meetmind.search.documents`), so ORM inserts never fetch tsvectors back.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-13
"""

from __future__ import annotations

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE transcript_segments ADD COLUMN search_tsv tsvector "
        "GENERATED ALWAYS AS (to_tsvector('english'::regconfig, coalesce(text, ''))) STORED"
    )
    op.execute(
        "CREATE INDEX ix_transcript_segments_search_tsv "
        "ON transcript_segments USING gin (search_tsv)"
    )
    op.execute("ALTER TABLE meetings ADD COLUMN search_notes text NOT NULL DEFAULT ''")
    op.execute(
        "ALTER TABLE meetings ADD COLUMN search_tsv tsvector GENERATED ALWAYS AS ("
        "setweight(to_tsvector('english'::regconfig, coalesce(title, '')), 'A') || "
        "setweight(to_tsvector('english'::regconfig, coalesce(search_notes, '')), 'B')"
        ") STORED"
    )
    op.execute("CREATE INDEX ix_meetings_search_tsv ON meetings USING gin (search_tsv)")
    op.execute(
        "CREATE INDEX ix_transcript_versions_current "
        "ON transcript_versions (meeting_id) WHERE is_current"
    )
    op.execute(BACKFILL_NOTES_SQL)


# Backfill notes for meetings that already have current intelligence (Phase 3 data), in the same
# order as `meetmind.search.documents.build_notes_text` (overview, key points, decisions, action
# items, questions, topics, keywords). Module-level so the integration test can run it on data.
BACKFILL_NOTES_SQL = """
        UPDATE meetings AS m SET search_notes = left(concat_ws(E'\\n',
            nullif(btrim(mi.payload->>'overview'), ''),
            (SELECT string_agg(value, E'\\n')
               FROM jsonb_array_elements_text(coalesce(mi.payload->'key_points', '[]'::jsonb))),
            (SELECT string_agg(d->>'text', E'\\n')
               FROM jsonb_array_elements(coalesce(mi.payload->'decisions', '[]'::jsonb)) d),
            coalesce(
                (SELECT string_agg(a.text, E'\\n' ORDER BY a.idx)
                   FROM action_items a WHERE a.intelligence_id = mi.id),
                (SELECT string_agg(ai->>'text', E'\\n')
                   FROM jsonb_array_elements(coalesce(mi.payload->'action_items', '[]'::jsonb)) ai)
            ),
            (SELECT string_agg(q->>'question', E'\\n')
               FROM jsonb_array_elements(coalesce(mi.payload->'questions', '[]'::jsonb)) q),
            (SELECT string_agg(t->>'title', E'\\n')
               FROM jsonb_array_elements(coalesce(mi.payload->'topics', '[]'::jsonb)) t),
            (SELECT string_agg(value, ', ')
               FROM jsonb_array_elements_text(coalesce(mi.payload->'keywords', '[]'::jsonb)))
        ), 200000)
        FROM meeting_intelligence mi
        WHERE mi.meeting_id = m.id AND mi.is_current AND mi.status = 'ok'
"""


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_transcript_versions_current")
    op.execute("DROP INDEX IF EXISTS ix_meetings_search_tsv")
    op.execute("ALTER TABLE meetings DROP COLUMN IF EXISTS search_tsv")
    op.execute("ALTER TABLE meetings DROP COLUMN IF EXISTS search_notes")
    op.execute("DROP INDEX IF EXISTS ix_transcript_segments_search_tsv")
    op.execute("ALTER TABLE transcript_segments DROP COLUMN IF EXISTS search_tsv")
