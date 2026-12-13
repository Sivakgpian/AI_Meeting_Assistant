"""Speaker naming hints from the meeting platform (bot captures only).

Attendee reports `speech_start` / `speech_stop` per participant with wall-clock timestamps; once
the recording is fetched they are converted to offsets in the recording. Later stages (speaker
identification, Phase 6) can overlap these intervals with diarization clusters to propose a
display name per cluster.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.db.models import CaptureSpeechEvent, MeetingParticipant

MAX_OPEN_TURN_S = 600.0  # a start without a stop is closed after this long (or at next start)


@dataclass(slots=True, frozen=True)
class SpeechHint:
    participant_id: str | None
    platform_participant_id: str
    name: str
    start_s: float
    end_s: float


async def participant_count(session: AsyncSession, meeting_id: str) -> int:
    rows = await session.scalars(
        select(MeetingParticipant.id).where(MeetingParticipant.meeting_id == meeting_id)
    )
    return len(rows.all())


async def speech_hints(session: AsyncSession, meeting_id: str) -> list[SpeechHint]:
    """Speaking intervals (recording offsets, seconds) per participant, sorted by start."""
    events = (
        await session.scalars(
            select(CaptureSpeechEvent)
            .where(
                CaptureSpeechEvent.meeting_id == meeting_id,
                CaptureSpeechEvent.offset_s.is_not(None),
            )
            .order_by(CaptureSpeechEvent.timestamp_ms, CaptureSpeechEvent.event_type.desc())
        )
    ).all()
    return pair_speech_events(
        [
            (
                e.participant_id,
                e.platform_participant_id,
                e.participant_name,
                e.event_type,
                float(e.offset_s or 0.0),
            )
            for e in events
        ]
    )


def pair_speech_events(
    events: list[tuple[str | None, str, str, str, float]],
) -> list[SpeechHint]:
    """Pair (participant_id, platform_id, name, event_type, offset_s) start/stop events."""
    open_turns: dict[str, tuple[str | None, str, float]] = {}
    hints: list[SpeechHint] = []
    for participant_id, platform_id, name, event_type, offset in sorted(events, key=lambda e: e[4]):
        if event_type == "speech_start":
            if platform_id in open_turns:
                pid, pname, start = open_turns.pop(platform_id)
                hints.append(SpeechHint(pid, platform_id, pname, start, offset))
            open_turns[platform_id] = (participant_id, name, offset)
        elif event_type == "speech_stop" and platform_id in open_turns:
            pid, pname, start = open_turns.pop(platform_id)
            if offset > start:
                hints.append(SpeechHint(pid, platform_id, pname, start, offset))
    for platform_id, (pid, pname, start) in open_turns.items():
        hints.append(SpeechHint(pid, platform_id, pname, start, start + MAX_OPEN_TURN_S))
    hints = [h for h in hints if h.end_s > max(h.start_s, 0.0)]
    hints.sort(key=lambda h: (h.start_s, h.end_s))
    return hints
