"""Final stage: refresh the meeting's search document and mark the meeting ready.

Segment tsvectors are generated columns (migration 0005), so every transcript version is
searchable as soon as it is written; this stage rebuilds the meeting-level notes text (title is
part of the generated meeting tsvector) and records how much of the current version is indexed.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from meetmind.db.models import MeetingStatus, TranscriptSegment, TranscriptVersion
from meetmind.pipeline.context import StageContext
from meetmind.search.documents import refresh_meeting_search


class IndexStage:
    name = "index"
    weight = 0.1

    def config(self, ctx: StageContext) -> dict[str, Any]:
        return {"version": 2}

    async def outputs_present(self, ctx: StageContext) -> bool:
        return False  # always cheap; always run

    async def run(self, ctx: StageContext) -> dict[str, Any]:
        current = await ctx.session.scalar(
            select(TranscriptVersion).where(
                TranscriptVersion.meeting_id == ctx.meeting.id,
                TranscriptVersion.is_current.is_(True),
            )
        )
        segments = 0
        if current:
            segments = int(
                await ctx.session.scalar(
                    select(func.count())
                    .select_from(TranscriptSegment)
                    .where(TranscriptSegment.version_id == current.id)
                )
                or 0
            )
        notes = await refresh_meeting_search(ctx.session, ctx.meeting.id)
        ctx.meeting.status = MeetingStatus.ready
        ctx.meeting.error = None
        await ctx.session.flush()
        await ctx.progress(1.0, "Meeting ready")
        return {
            "segments": segments,
            "has_transcript": bool(current),
            "notes_indexed_chars": len(notes),
        }
