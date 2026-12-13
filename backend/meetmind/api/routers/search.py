"""Phase 4: full-text search across visible meetings."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Query

from meetmind.api.schemas.search import SearchOut
from meetmind.auth.deps import CurrentUser, SessionDep
from meetmind.search.query import SearchFilters, parse_bound, search

router = APIRouter(tags=["search"])


@router.get("/search", response_model=SearchOut)
async def search_meetings(
    session: SessionDep,
    user: CurrentUser,
    q: str = Query(min_length=1, max_length=300, description='websearch syntax: "phrase", or, -x'),
    team_id: str | None = None,
    speaker: str | None = Query(default=None, max_length=200, description="Speaker name contains"),
    platform: str | None = None,
    from_: str | None = Query(default=None, alias="from", description="YYYY-MM-DD or ISO 8601"),
    to: str | None = Query(default=None, description="YYYY-MM-DD (inclusive) or ISO 8601"),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=10_000),
    per_meeting: int = Query(default=3, ge=1, le=10),
) -> SearchOut:
    filters = SearchFilters(
        team_id=team_id or None,
        speaker=speaker or None,
        platform=platform or None,
        starts_from=parse_bound(from_, end=False),
        starts_before=parse_bound(to, end=True),
    )
    result = await search(
        session, user, q, filters, limit=limit, offset=offset, per_meeting=per_meeting
    )
    return SearchOut.model_validate(
        {
            "query": result.query,
            "total_meetings": result.total_meetings,
            "total_segments": result.total_segments,
            "limit": limit,
            "offset": offset,
            "took_ms": result.took_ms,
            "items": [asdict(item) for item in result.items],
        }
    )
