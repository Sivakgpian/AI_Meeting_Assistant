"""Full-text search across the meetings a user may read, grouped by meeting.

Matching uses `websearch_to_tsquery('english', q)` (quoted phrases, `or`, `-exclusion`) against
the generated tsvectors from migration 0005: transcript segments of current versions only, and
the meeting document (title weight A + notes weight B). Ranking per meeting combines the notes
rank, the best segment rank and the damped sum of all segment ranks. Snippets come from
`ts_headline` on the returned page only, delimited with private-use sentinels and split into
parts here, so the API never ships HTML built from transcript text.
"""

from __future__ import annotations

import time as _time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql import Select

from meetmind.core.errors import ValidationError
from meetmind.db.models import Meeting, MeetingSpeaker, Team, TranscriptVersion, User
from meetmind.meetings.access import visible_meetings_query
from meetmind.meetings.speakers import resolve

HL_START = ""
HL_STOP = ""
_HEADLINE_OPTS = (
    f'StartSel="{HL_START}", StopSel="{HL_STOP}", MaxWords=28, MinWords=10, '
    'MaxFragments=2, FragmentDelimiter=" ... "'
)
_TITLE_OPTS = f'StartSel="{HL_START}", StopSel="{HL_STOP}", HighlightAll=true'
_REGCONFIG: sa.ColumnElement[Any] = sa.literal_column("'english'::regconfig")

# Columns added by migration 0005 are not mapped on the ORM; address them by name.
_segments = sa.table(
    "transcript_segments",
    sa.column("id", sa.String),
    sa.column("version_id", sa.String),
    sa.column("start_s", sa.Float),
    sa.column("end_s", sa.Float),
    sa.column("text", sa.Text),
    sa.column("speaker_key", sa.String),
    sa.column("search_tsv", TSVECTOR),
)
_MEETING_TSV = sa.literal_column("meetings.search_tsv", TSVECTOR)
_MEETING_NOTES = sa.literal_column("meetings.search_notes", sa.Text)


@dataclass(slots=True)
class SearchFilters:
    team_id: str | None = None
    speaker: str | None = None
    platform: str | None = None
    starts_from: datetime | None = None  # inclusive
    starts_before: datetime | None = None  # exclusive


@dataclass(slots=True)
class SnippetPart:
    text: str
    hit: bool


@dataclass(slots=True)
class SegmentHit:
    segment_id: str
    start_s: float
    end_s: float
    speaker_id: str | None
    speaker_name: str | None
    snippet: list[SnippetPart]
    rank: float


@dataclass(slots=True)
class MeetingHit:
    meeting_id: str
    title: str
    title_snippet: list[SnippetPart]
    starts_at: datetime
    duration_s: float | None
    platform: str
    status: str
    team_id: str | None
    team_name: str | None
    score: float
    segment_matches: int
    notes_match: bool
    notes_snippet: list[SnippetPart] | None
    segments: list[SegmentHit] = field(default_factory=list)


@dataclass(slots=True)
class SearchResult:
    query: str
    total_meetings: int
    total_segments: int
    items: list[MeetingHit]
    took_ms: float


def parse_bound(value: str | None, *, end: bool) -> datetime | None:
    """`YYYY-MM-DD` means that UTC day (an end bound covers the whole day); a full ISO datetime
    is used as given (naive values are UTC). Returns an inclusive start or exclusive end."""
    if value is None or not value.strip():
        return None
    raw = value.strip()
    try:
        if len(raw) == 10:
            day = datetime.fromisoformat(raw).replace(tzinfo=UTC)
            return day + timedelta(days=1) if end else day
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValidationError(f"Invalid date: {value!r}; use YYYY-MM-DD or ISO 8601") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    # An explicit end instant is inclusive; nudge it so the query can use `<`.
    return parsed + timedelta(microseconds=1) if end else parsed


def split_snippet(text: str | None) -> list[SnippetPart]:
    """Turn a sentinel-delimited headline into plain/highlighted parts."""
    if not text:
        return []
    parts: list[SnippetPart] = []
    rest = text
    while rest:
        start = rest.find(HL_START)
        if start < 0:
            parts.append(SnippetPart(rest, False))
            break
        if start > 0:
            parts.append(SnippetPart(rest[:start], False))
        stop = rest.find(HL_STOP, start + 1)
        if stop < 0:
            parts.append(SnippetPart(rest[start + 1 :], True))
            break
        parts.append(SnippetPart(rest[start + 1 : stop], True))
        rest = rest[stop + 1 :]
    merged: list[SnippetPart] = []
    for part in parts:
        if not part.text:
            continue
        if merged and merged[-1].hit == part.hit:
            merged[-1] = SnippetPart(merged[-1].text + part.text, part.hit)
        else:
            merged.append(part)
    return merged


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _visible(user: User, filters: SearchFilters) -> Select[Any]:
    base = visible_meetings_query(user)
    if filters.team_id:
        base = base.where(Meeting.team_id == filters.team_id)
    if filters.platform:
        base = base.where(Meeting.platform == filters.platform)
    if filters.starts_from:
        base = base.where(Meeting.starts_at >= filters.starts_from)
    if filters.starts_before:
        base = base.where(Meeting.starts_at < filters.starts_before)
    return base


def _segment_matches(user: User, filters: SearchFilters, tsq: Any) -> Select[Any]:
    """Matching segments of current transcript versions in visible meetings."""
    seg = _segments
    ver = TranscriptVersion
    rank = sa.func.ts_rank_cd(seg.c.search_tsv, tsq)
    visible_ids = _visible(user, filters).with_only_columns(Meeting.id)
    stmt = (
        sa.select(
            ver.meeting_id.label("meeting_id"),
            seg.c.id.label("segment_id"),
            seg.c.start_s,
            seg.c.end_s,
            seg.c.text,
            seg.c.speaker_key,
            rank.label("rank"),
        )
        .select_from(seg.join(ver, ver.id == seg.c.version_id))
        .where(
            ver.is_current.is_(True),
            ver.meeting_id.in_(visible_ids),
            seg.c.search_tsv.op("@@")(tsq),
        )
    )
    if filters.speaker and filters.speaker.strip():
        ms = aliased(MeetingSpeaker)
        root = aliased(MeetingSpeaker)
        name = sa.func.coalesce(root.display_name, ms.display_name, seg.c.speaker_key)
        stmt = (
            stmt.outerjoin(ms, (ms.meeting_id == ver.meeting_id) & (ms.key == seg.c.speaker_key))
            .outerjoin(root, root.id == ms.merged_into_id)
            .where(name.ilike(f"%{_escape_like(filters.speaker.strip())}%", escape="\\"))
        )
    return stmt


async def search(
    session: AsyncSession,
    user: User,
    q: str,
    filters: SearchFilters,
    *,
    limit: int = 20,
    offset: int = 0,
    per_meeting: int = 3,
) -> SearchResult:
    began = _time.perf_counter()
    query = q.strip()
    if not query:
        raise ValidationError("Enter something to search for")
    tsq = sa.func.websearch_to_tsquery(_REGCONFIG, sa.bindparam("q", query, type_=sa.Text))
    shape = (await session.execute(sa.select(sa.func.numnode(tsq), sa.func.querytree(tsq)))).one()
    nodes, tree = shape[0], shape[1]
    if not nodes:  # only stop words / punctuation: nothing can match
        return SearchResult(query, 0, 0, [], round((_time.perf_counter() - began) * 1000, 1))
    if tree == "T":
        # Only exclusions (e.g. `-draft`, `x or -y`): the GIN index cannot serve it and it would
        # match nearly every line of every meeting, so ask for a word to look for instead.
        raise ValidationError(
            "Add at least one word to search for; exclusions alone match everything"
        )

    seg_cte = _segment_matches(user, filters, tsq).cte("seg")
    seg_agg = (
        sa.select(
            seg_cte.c.meeting_id,
            sa.func.count().label("seg_count"),
            sa.func.max(seg_cte.c.rank).label("seg_max"),
            sa.func.sum(seg_cte.c.rank).label("seg_sum"),
        )
        .group_by(seg_cte.c.meeting_id)
        .cte("seg_agg")
    )
    speaker_filter = bool(filters.speaker and filters.speaker.strip())
    if speaker_filter:
        # Notes are not attributable to a speaker: only that speaker's lines can match.
        hits = sa.select(
            seg_agg.c.meeting_id.label("meeting_id"),
            seg_agg.c.seg_count,
            sa.literal(0.0, sa.Float).label("notes_rank"),
            (seg_agg.c.seg_max + sa.func.ln(1 + seg_agg.c.seg_sum)).label("score"),
        ).cte("hits")
    else:
        notes = (
            _visible(user, filters)
            .with_only_columns(
                Meeting.id.label("meeting_id"),
                sa.func.ts_rank_cd(_MEETING_TSV, tsq).label("notes_rank"),
            )
            .where(_MEETING_TSV.op("@@")(tsq))
            .cte("notes")
        )
        notes_rank = sa.func.coalesce(notes.c.notes_rank, 0.0)
        hits = (
            sa.select(
                sa.func.coalesce(seg_agg.c.meeting_id, notes.c.meeting_id).label("meeting_id"),
                sa.func.coalesce(seg_agg.c.seg_count, 0).label("seg_count"),
                notes_rank.label("notes_rank"),
                (
                    notes_rank
                    + sa.func.coalesce(seg_agg.c.seg_max, 0.0)
                    + sa.func.ln(1 + sa.func.coalesce(seg_agg.c.seg_sum, 0.0))
                ).label("score"),
            )
            .select_from(seg_agg.join(notes, notes.c.meeting_id == seg_agg.c.meeting_id, full=True))
            .cte("hits")
        )

    totals = (
        await session.execute(
            sa.select(
                sa.func.count(), sa.func.coalesce(sa.func.sum(hits.c.seg_count), 0)
            ).select_from(hits)
        )
    ).one()
    total_meetings, total_segments = int(totals[0]), int(totals[1])
    if total_meetings == 0 or offset >= total_meetings:
        return SearchResult(
            query,
            total_meetings,
            total_segments,
            [],
            round((_time.perf_counter() - began) * 1000, 1),
        )

    # Title and notes share one tsvector; recompute the notes part for the page rows only to
    # tell a notes hit from a title-only hit.
    notes_hit = sa.func.to_tsvector(_REGCONFIG, _MEETING_NOTES).op("@@")(tsq)
    page_rows = (
        await session.execute(
            sa.select(
                hits.c.meeting_id,
                hits.c.seg_count,
                hits.c.notes_rank,
                hits.c.score,
                Meeting.title,
                Meeting.starts_at,
                Meeting.duration_s,
                Meeting.platform,
                Meeting.status,
                Meeting.team_id,
                sa.func.ts_headline(_REGCONFIG, Meeting.title, tsq, _TITLE_OPTS).label("title_hl"),
                sa.case(
                    (
                        (hits.c.notes_rank > 0) & notes_hit,
                        sa.func.ts_headline(_REGCONFIG, _MEETING_NOTES, tsq, _HEADLINE_OPTS),
                    ),
                    else_=sa.null(),
                ).label("notes_hl"),
            )
            .select_from(hits.join(Meeting, Meeting.id == hits.c.meeting_id))
            .order_by(hits.c.score.desc(), Meeting.starts_at.desc(), Meeting.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    page_ids = [r.meeting_id for r in page_rows]

    # Top segments per page meeting, with headlines computed only for those rows.
    seg_page = _segment_matches(user, filters, tsq).where(
        TranscriptVersion.meeting_id.in_(page_ids)
    )
    ranked = seg_page.subquery("ranked_src")
    numbered = sa.select(
        ranked,
        sa.func.row_number()
        .over(
            partition_by=ranked.c.meeting_id,
            order_by=(ranked.c.rank.desc(), ranked.c.start_s),
        )
        .label("rn"),
    ).subquery("numbered")
    seg_rows = (
        await session.execute(
            sa.select(
                numbered.c.meeting_id,
                numbered.c.segment_id,
                numbered.c.start_s,
                numbered.c.end_s,
                numbered.c.speaker_key,
                numbered.c.rank,
                sa.func.ts_headline(_REGCONFIG, numbered.c.text, tsq, _HEADLINE_OPTS).label("hl"),
            )
            .where(numbered.c.rn <= per_meeting)
            .order_by(numbered.c.meeting_id, numbered.c.rn)
        )
    ).all()

    speaker_rows = (
        await session.scalars(
            sa.select(MeetingSpeaker).where(MeetingSpeaker.meeting_id.in_(page_ids))
        )
    ).all()
    by_meeting: dict[str, dict[str, MeetingSpeaker]] = {}
    for row in speaker_rows:
        by_meeting.setdefault(row.meeting_id, {})[row.id] = row
    resolved_by_key: dict[tuple[str, str], MeetingSpeaker] = {}
    for meeting_id, by_id in by_meeting.items():
        for row in by_id.values():
            resolved_by_key[(meeting_id, row.key)] = resolve(row, by_id)

    segments_by_meeting: dict[str, list[SegmentHit]] = {}
    for r in seg_rows:
        speaker = resolved_by_key.get((r.meeting_id, r.speaker_key or ""))
        segments_by_meeting.setdefault(r.meeting_id, []).append(
            SegmentHit(
                segment_id=r.segment_id,
                start_s=float(r.start_s),
                end_s=float(r.end_s),
                speaker_id=speaker.id if speaker else None,
                speaker_name=speaker.display_name if speaker else r.speaker_key,
                snippet=split_snippet(r.hl),
                rank=round(float(r.rank), 6),
            )
        )

    team_ids = {r.team_id for r in page_rows if r.team_id}
    teams = (
        {
            t.id: t.name
            for t in (await session.scalars(sa.select(Team).where(Team.id.in_(team_ids)))).all()
        }
        if team_ids
        else {}
    )
    items = [
        MeetingHit(
            meeting_id=r.meeting_id,
            title=r.title,
            title_snippet=split_snippet(r.title_hl) or [SnippetPart(r.title, False)],
            starts_at=r.starts_at,
            duration_s=r.duration_s,
            platform=r.platform,
            status=r.status,
            team_id=r.team_id,
            team_name=teams.get(r.team_id or ""),
            score=round(float(r.score), 6),
            segment_matches=int(r.seg_count),
            notes_match=r.notes_hl is not None,
            notes_snippet=split_snippet(r.notes_hl) if r.notes_hl else None,
            segments=segments_by_meeting.get(r.meeting_id, []),
        )
        for r in page_rows
    ]
    return SearchResult(
        query,
        total_meetings,
        total_segments,
        items,
        round((_time.perf_counter() - began) * 1000, 1),
    )
