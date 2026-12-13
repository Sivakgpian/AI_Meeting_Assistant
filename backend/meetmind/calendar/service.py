"""Calendar sync and "invite the notetaker" auto-join.

* `sync_connection` downloads one feed, expands the next `calendar_lookahead_h` hours, finds a
  Meet/Teams/Zoom link in each event (Phase 5 `detect_meeting_url`) and upserts occurrences.
* `schedule_due_events` (every minute in the worker) asks Phase 5 `schedule_bot` to send the
  bot to events of auto-join connections that start within `calendar_join_window_s`.
  One bot per (normalized URL, start time) per organization: when two people's calendars
  contain the same meeting, the second event reuses the first one's bot.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from meetmind.audit.service import record_audit
from meetmind.calendar.fetch import CalendarFetchError, fetch_ics
from meetmind.calendar.ics import CalendarParseError, Occurrence, parse_occurrences
from meetmind.core.crypto import decrypt_text
from meetmind.core.errors import MeetMindError
from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import (
    CalendarConnection,
    CalendarEvent,
    CalendarEventStatus,
    Meeting,
    MeetingSource,
    MeetingStatus,
    Platform,
    User,
    Visibility,
)

log = get_logger(__name__)

PAST_WINDOW = timedelta(hours=1)  # keep events that started recently (late joins, display)
KEEP_HISTORY = timedelta(days=7)  # finished events are pruned after this
_AUTOJOIN_LOCK = 7_301_001  # pg advisory lock id: one scheduler at a time across workers
_ACTIVE = (CalendarEventStatus.upcoming.value, CalendarEventStatus.no_link.value)


@dataclass(frozen=True)
class SyncResult:
    events: int
    with_link: int


def _detect(text_: str) -> tuple[str, str] | None:
    """Phase 5 contract, imported lazily so calendar sync works before capture is installed."""
    try:
        from meetmind.capture.urls import detect_meeting_url
    except ImportError:  # pragma: no cover - only when the capture module is absent
        log.warning("calendar.url_detection_unavailable")
        return None
    return detect_meeting_url(text_)


def _status_for(row: CalendarEvent, occ: Occurrence, has_link: bool) -> str:
    if occ.cancelled:
        return CalendarEventStatus.cancelled.value
    if row.status in (CalendarEventStatus.scheduled.value, CalendarEventStatus.failed.value):
        return row.status  # never re-schedule automatically after a bot was sent or failed
    return CalendarEventStatus.upcoming.value if has_link else CalendarEventStatus.no_link.value


async def sync_connection(
    session: AsyncSession, conn: CalendarConnection, *, now: datetime | None = None
) -> SyncResult:
    """Fetch and upsert one connection. Fetch/parse errors are stored on the connection and
    re-raised as CalendarFetchError so callers can report them."""
    now = now or utcnow()
    settings = get_settings()
    window_end = now + timedelta(hours=settings.calendar_lookahead_h)
    try:
        data = await fetch_ics(decrypt_text(conn.url_encrypted))
        occurrences = parse_occurrences(data, now - PAST_WINDOW, window_end)
    except (CalendarFetchError, CalendarParseError) as exc:
        conn.error = str(exc)[:1000]
        conn.last_synced_at = now
        raise CalendarFetchError(str(exc)) from exc

    existing = {
        (row.uid, row.recurrence_id): row
        for row in (
            await session.scalars(
                select(CalendarEvent).where(CalendarEvent.connection_id == conn.id)
            )
        ).all()
    }
    seen: set[tuple[str, str]] = set()
    with_link = 0
    for occ in occurrences:
        key = (occ.uid, occ.recurrence_id)
        if key in seen:
            continue
        seen.add(key)
        found = _detect(occ.link_text) if occ.link_text else None
        if found:
            with_link += 1
        row = existing.get(key)
        if row is None:
            row = CalendarEvent(
                connection_id=conn.id,
                org_id=conn.org_id,
                uid=occ.uid,
                recurrence_id=occ.recurrence_id,
                status=CalendarEventStatus.upcoming.value,
            )
            session.add(row)
        if row.status == CalendarEventStatus.scheduled.value and row.starts_at != occ.starts_at:
            # A one-off event moved after its bot was scheduled: keep the record of the old bot
            # but let the new time be scheduled again.
            row.status = CalendarEventStatus.upcoming.value
            row.bot_session_id = None
            row.meeting_id = None
        row.title = occ.title
        row.starts_at = occ.starts_at
        row.ends_at = occ.ends_at
        row.meeting_url = found[1] if found else None
        row.platform = found[0] if found else None
        row.status = _status_for(row, occ, found is not None)

    # Future events that disappeared from the feed were deleted or moved out of the window.
    for key, row in existing.items():
        if key not in seen and row.starts_at > now and row.status in _ACTIVE:
            row.status = CalendarEventStatus.cancelled.value
    await session.execute(
        delete(CalendarEvent).where(
            CalendarEvent.connection_id == conn.id, CalendarEvent.ends_at < now - KEEP_HISTORY
        )
    )
    conn.error = None
    conn.last_synced_at = now
    await session.flush()
    return SyncResult(events=len(seen), with_link=with_link)


async def sync_all(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    async with session_factory() as session:
        ids = list(
            (
                await session.scalars(
                    select(CalendarConnection.id)
                    .join(User, User.id == CalendarConnection.user_id)
                    .where(User.is_active.is_(True))
                )
            ).all()
        )
    ok = failed = 0
    for conn_id in ids:
        async with session_factory() as session:
            conn = await session.get(CalendarConnection, conn_id)
            if conn is None:
                continue
            try:
                await sync_connection(session, conn)
                ok += 1
            except CalendarFetchError as exc:
                failed += 1
                log.warning("calendar.sync_failed", connection_id=conn_id, error=str(exc))
            except Exception as exc:  # noqa: BLE001 (one broken feed must not stop the others)
                await session.rollback()
                failed += 1
                log.error("calendar.sync_crashed", connection_id=conn_id, error=str(exc))
                continue
            await session.commit()
    return {"connections": len(ids), "ok": ok, "failed": failed}


async def schedule_event_bot(
    session: AsyncSession,
    event: CalendarEvent,
    conn: CalendarConnection,
    *,
    actor_user_id: str | None,
    now: datetime | None = None,
) -> CalendarEvent:
    """Send the notetaker to one event (auto-join or the "send notetaker" button)."""
    now = now or utcnow()
    if not event.meeting_url:
        event.status = CalendarEventStatus.no_link.value
        return event
    twin = await session.scalar(
        select(CalendarEvent).where(
            CalendarEvent.org_id == event.org_id,
            CalendarEvent.meeting_url == event.meeting_url,
            CalendarEvent.starts_at == event.starts_at,
            CalendarEvent.bot_session_id.is_not(None),
            CalendarEvent.id != event.id,
        )
    )
    if twin is not None:
        event.bot_session_id = twin.bot_session_id
        event.meeting_id = twin.meeting_id
        event.status = CalendarEventStatus.scheduled.value
        event.error = None
        return event
    try:
        from meetmind.capture.service import schedule_bot  # Phase 5 contract
    except ImportError:
        event.status = CalendarEventStatus.failed.value
        event.error = "Meeting capture (Phase 5) is not installed on this server"
        return event

    try:
        async with session.begin_nested():
            meeting = Meeting(
                org_id=event.org_id,
                team_id=conn.default_team_id,
                owner_user_id=conn.user_id,
                title=event.title[:300],
                starts_at=event.starts_at,
                platform=event.platform or Platform.other.value,
                source=MeetingSource.bot.value,
                status=MeetingStatus.scheduled.value,
                visibility=(Visibility.team if conn.default_team_id else Visibility.private).value,
                external_ref={
                    "calendar_event_id": event.id,
                    "calendar_uid": event.uid,
                    "calendar_connection_id": conn.id,
                },
            )
            session.add(meeting)
            await session.flush()
            bot = await schedule_bot(
                session,
                meeting=meeting,
                meeting_url=event.meeting_url,
                join_at=event.starts_at if event.starts_at > now else None,
                created_by_user_id=conn.user_id,
            )
    except MeetMindError as exc:
        event.status = CalendarEventStatus.failed.value
        event.error = exc.message[:1000]
        log.warning("calendar.schedule_failed", event_id=event.id, error=exc.message)
        return event
    except Exception as exc:  # noqa: BLE001
        # Anything unexpected (e.g. a bug or a database error inside the capture module) fails
        # this one event; the savepoint already rolled back its meeting. Letting it escape would
        # roll back the whole tick, including bots already created at Attendee for earlier
        # events, which would then be created a second time on the next tick.
        event.status = CalendarEventStatus.failed.value
        event.error = "Could not schedule the notetaker because of a server error"
        log.error("calendar.schedule_crashed", event_id=event.id, error=str(exc))
        return event
    event.bot_session_id = bot.id
    event.meeting_id = meeting.id
    event.status = CalendarEventStatus.scheduled.value
    event.error = None
    record_audit(
        session,
        action="calendar.bot_scheduled",
        org_id=event.org_id,
        actor_user_id=actor_user_id,
        target_type="meeting",
        target_id=meeting.id,
        meta={
            "event_id": event.id,
            "bot_session_id": bot.id,
            "platform": event.platform,
            "starts_at": event.starts_at.isoformat(),
            "auto": actor_user_id is None,
        },
    )
    return event


async def schedule_due_events(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Schedule bots for auto-join events starting soon. Returns how many were handled."""
    now = now or utcnow()
    got_lock = await session.scalar(
        text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": _AUTOJOIN_LOCK}
    )
    if not got_lock:
        return 0
    window = timedelta(seconds=get_settings().calendar_join_window_s)
    rows = (
        await session.execute(
            select(CalendarEvent, CalendarConnection)
            .join(CalendarConnection, CalendarConnection.id == CalendarEvent.connection_id)
            .join(User, User.id == CalendarConnection.user_id)
            .where(
                CalendarConnection.auto_join.is_(True),
                User.is_active.is_(True),  # a deactivated user's calendar sends no bots
                User.org_id == CalendarConnection.org_id,
                CalendarEvent.status == CalendarEventStatus.upcoming.value,
                CalendarEvent.meeting_url.is_not(None),
                CalendarEvent.starts_at <= now + window,
                CalendarEvent.ends_at > now,
            )
            .order_by(CalendarEvent.starts_at, CalendarEvent.created_at)
        )
    ).all()
    for event, conn in rows:
        await schedule_event_bot(session, event, conn, actor_user_id=None, now=now)
        await session.flush()
    return len(rows)
