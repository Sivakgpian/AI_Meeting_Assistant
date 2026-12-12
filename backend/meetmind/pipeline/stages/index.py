"""Final stage: mark the meeting ready. Full-text indexing arrives in Phase 4."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from meetmind.db.models import MeetingStatus, TranscriptSegment, TranscriptVersion
from meetmind.pipeline.context import StageContext


class IndexStage:
    name = "index"
    weight = 0.1

    def config(self, ctx: StageContext) -> dict[str, Any]:
        return {"version": 1}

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
        ctx.meeting.status = MeetingStatus.ready
        ctx.meeting.error = None
        await ctx.session.flush()
        await ctx.progress(1.0, "Meeting ready")
        return {"segments": segments, "has_transcript": bool(current)}
