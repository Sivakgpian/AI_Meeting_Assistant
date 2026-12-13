"""Phase 4 search responses."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class SnippetPartOut(BaseModel):
    text: str
    hit: bool


class SegmentHitOut(BaseModel):
    segment_id: str
    start_s: float
    end_s: float
    speaker_id: str | None
    speaker_name: str | None
    snippet: list[SnippetPartOut]
    rank: float


class MeetingHitOut(BaseModel):
    meeting_id: str
    title: str
    title_snippet: list[SnippetPartOut]
    starts_at: datetime
    duration_s: float | None
    platform: str
    status: str
    team_id: str | None
    team_name: str | None
    score: float
    segment_matches: int
    notes_match: bool
    notes_snippet: list[SnippetPartOut] | None
    segments: list[SegmentHitOut]


class SearchOut(BaseModel):
    query: str
    total_meetings: int
    total_segments: int
    limit: int
    offset: int
    took_ms: float
    items: list[MeetingHitOut]
