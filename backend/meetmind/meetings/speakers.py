"""Speaker resolution (merges) and aggregation for API responses."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.core.errors import NotFoundError, ValidationError
from meetmind.db.models import MeetingSpeaker, User


@dataclass(slots=True)
class ResolvedSpeakers:
    by_key: dict[str, MeetingSpeaker]  # cluster key -> resolved (post-merge) speaker row
    rows: list[MeetingSpeaker]  # all rows for the meeting, including merged ones
    users: dict[str, User]


async def load_speakers(session: AsyncSession, meeting_id: str) -> ResolvedSpeakers:
    rows = list(
        (
            await session.scalars(
                select(MeetingSpeaker)
                .where(MeetingSpeaker.meeting_id == meeting_id)
                .order_by(MeetingSpeaker.order_index)
            )
        ).all()
    )
    by_id = {r.id: r for r in rows}
    by_key: dict[str, MeetingSpeaker] = {}
    for r in rows:
        by_key[r.key] = resolve(r, by_id)
    user_ids = {r.user_id for r in rows if r.user_id}
    users = (
        {u.id: u for u in (await session.scalars(select(User).where(User.id.in_(user_ids)))).all()}
        if user_ids
        else {}
    )
    return ResolvedSpeakers(by_key=by_key, rows=rows, users=users)


def resolve(row: MeetingSpeaker, by_id: dict[str, MeetingSpeaker]) -> MeetingSpeaker:
    seen: set[str] = set()
    cur = row
    while cur.merged_into_id and cur.merged_into_id in by_id and cur.id not in seen:
        seen.add(cur.id)
        cur = by_id[cur.merged_into_id]
    return cur


def aggregate(resolved: ResolvedSpeakers) -> dict[str, dict[str, float]]:
    """Talk time / words / segments summed into the resolved speaker."""
    totals: dict[str, dict[str, float]] = {}
    for r in resolved.rows:
        target = resolved.by_key[r.key]
        t = totals.setdefault(target.id, {"talk_time_s": 0.0, "word_count": 0, "segment_count": 0})
        t["talk_time_s"] += r.talk_time_s
        t["word_count"] += r.word_count
        t["segment_count"] += r.segment_count
    return totals


async def get_speaker(session: AsyncSession, meeting_id: str, speaker_id: str) -> MeetingSpeaker:
    speaker = await session.get(MeetingSpeaker, speaker_id)
    if speaker is None or speaker.meeting_id != meeting_id:
        raise NotFoundError("Speaker not found")
    return speaker


async def merge_speakers(
    session: AsyncSession, meeting_id: str, source_id: str, into_id: str
) -> MeetingSpeaker:
    if source_id == into_id:
        raise ValidationError("Cannot merge a speaker into itself")
    source = await get_speaker(session, meeting_id, source_id)
    target = await get_speaker(session, meeting_id, into_id)
    resolved = await load_speakers(session, meeting_id)
    by_id = {r.id: r for r in resolved.rows}
    root_target = resolve(target, by_id)
    if root_target.id == source.id:
        raise ValidationError("That would create a merge cycle")
    # Re-point anything already merged into the source, then the source itself.
    for r in resolved.rows:
        if r.merged_into_id == source.id:
            r.merged_into_id = root_target.id
    source.merged_into_id = root_target.id
    await session.flush()
    return root_target


async def unmerge_speaker(
    session: AsyncSession, meeting_id: str, speaker_id: str
) -> MeetingSpeaker:
    speaker = await get_speaker(session, meeting_id, speaker_id)
    speaker.merged_into_id = None
    await session.flush()
    return speaker
