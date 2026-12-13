"""Calendar connections (secret iCal addresses) and upcoming events (Phase 7)."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select

from meetmind.api.request_info import client_ip
from meetmind.api.schemas.common import Message
from meetmind.api.schemas.enterprise import (
    CalendarConnectionCreate,
    CalendarConnectionOut,
    CalendarConnectionUpdate,
    CalendarEventOut,
    CalendarSyncOut,
)
from meetmind.audit.service import record_audit
from meetmind.auth.deps import CurrentUser, SessionDep, get_team_role
from meetmind.calendar import service
from meetmind.calendar.fetch import CalendarFetchError, normalize_ics_url, url_host
from meetmind.core.crypto import encrypt_text
from meetmind.core.errors import ConflictError, NotFoundError, ValidationError
from meetmind.db.base import utcnow
from meetmind.db.models import (
    CalendarConnection,
    CalendarEvent,
    CalendarEventStatus,
    CalendarKind,
    Team,
    User,
)

router = APIRouter(prefix="/calendar", tags=["calendar"])

MAX_CONNECTIONS_PER_USER = 10


async def _connection_for(session: SessionDep, user: User, conn_id: str) -> CalendarConnection:
    conn = await session.get(CalendarConnection, conn_id)
    if conn is None or conn.user_id != user.id:
        raise NotFoundError("Calendar not found")
    return conn


async def _check_team(session: SessionDep, user: User, team_id: str | None) -> None:
    if not team_id:
        return
    team = await session.get(Team, team_id)
    if team is None or team.org_id != user.org_id:
        raise ValidationError("Unknown team")
    if not user.is_org_admin and await get_team_role(session, user, team_id) is None:
        raise ValidationError("You are not a member of that team")


async def _out(session: SessionDep, conns: list[CalendarConnection]) -> list[CalendarConnectionOut]:
    counts: dict[str, int] = {}
    if conns:
        rows = await session.execute(
            select(CalendarEvent.connection_id, func.count())
            .where(
                CalendarEvent.connection_id.in_([c.id for c in conns]),
                CalendarEvent.ends_at > utcnow(),
                CalendarEvent.status != CalendarEventStatus.cancelled.value,
            )
            .group_by(CalendarEvent.connection_id)
        )
        counts = {cid: int(n) for cid, n in rows.all()}
    return [
        CalendarConnectionOut.model_validate(c).model_copy(
            update={"upcoming_count": counts.get(c.id, 0)}
        )
        for c in conns
    ]


@router.get("/connections", response_model=list[CalendarConnectionOut])
async def list_connections(session: SessionDep, user: CurrentUser) -> list[CalendarConnectionOut]:
    rows = await session.scalars(
        select(CalendarConnection)
        .where(CalendarConnection.user_id == user.id)
        .order_by(CalendarConnection.created_at)
    )
    return await _out(session, list(rows.all()))


@router.post("/connections", response_model=CalendarSyncOut, status_code=201)
async def add_connection(
    body: CalendarConnectionCreate, session: SessionDep, user: CurrentUser, request: Request
) -> CalendarSyncOut:
    count = await session.scalar(
        select(func.count())
        .select_from(CalendarConnection)
        .where(CalendarConnection.user_id == user.id)
    )
    if int(count or 0) >= MAX_CONNECTIONS_PER_USER:
        raise ConflictError(f"At most {MAX_CONNECTIONS_PER_USER} calendars per person")
    await _check_team(session, user, body.default_team_id)
    try:
        url = normalize_ics_url(body.ics_url)
    except CalendarFetchError as exc:
        raise ValidationError(str(exc)) from exc
    conn = CalendarConnection(
        org_id=user.org_id,
        user_id=user.id,
        kind=CalendarKind.ics.value,
        name=body.name.strip(),
        url_encrypted=encrypt_text(url),
        url_host=url_host(url),
        auto_join=body.auto_join,
        default_team_id=body.default_team_id,
    )
    session.add(conn)
    await session.flush()
    try:
        result = await service.sync_connection(session, conn)
    except CalendarFetchError as exc:
        # Nothing is saved for an address that does not work.
        await session.rollback()
        raise ValidationError(f"Could not read this calendar: {exc}") from exc
    record_audit(
        session,
        action="calendar.connected",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="calendar_connection",
        target_id=conn.id,
        ip=client_ip(request),
        meta={"host": conn.url_host, "auto_join": conn.auto_join},
    )
    out = (await _out(session, [conn]))[0]
    return CalendarSyncOut(
        connection=out, events_found=result.events, with_meeting_link=result.with_link
    )


@router.patch("/connections/{conn_id}", response_model=CalendarConnectionOut)
async def update_connection(
    conn_id: str,
    body: CalendarConnectionUpdate,
    session: SessionDep,
    user: CurrentUser,
    request: Request,
) -> CalendarConnectionOut:
    conn = await _connection_for(session, user, conn_id)
    changes = body.model_dump(exclude_unset=True)
    # name and auto_join are NOT NULL columns: an explicit null means "no change", not a 500.
    changes = {k: v for k, v in changes.items() if v is not None or k == "default_team_id"}
    if "default_team_id" in changes:
        await _check_team(session, user, changes["default_team_id"])
    for key, value in changes.items():
        setattr(conn, key, value.strip() if isinstance(value, str) and key == "name" else value)
    record_audit(
        session,
        action="calendar.updated",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="calendar_connection",
        target_id=conn.id,
        ip=client_ip(request),
        meta={k: str(v) for k, v in changes.items()},
    )
    await session.flush()
    return (await _out(session, [conn]))[0]


@router.delete("/connections/{conn_id}", response_model=Message)
async def remove_connection(
    conn_id: str, session: SessionDep, user: CurrentUser, request: Request
) -> Message:
    conn = await _connection_for(session, user, conn_id)
    record_audit(
        session,
        action="calendar.removed",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="calendar_connection",
        target_id=conn.id,
        ip=client_ip(request),
        meta={"host": conn.url_host},
    )
    await session.delete(conn)
    return Message(message="Calendar removed; already scheduled bots are not cancelled")


@router.post("/connections/{conn_id}/sync", response_model=CalendarSyncOut)
async def sync_now(conn_id: str, session: SessionDep, user: CurrentUser) -> CalendarSyncOut:
    conn = await _connection_for(session, user, conn_id)
    try:
        result = await service.sync_connection(session, conn)
    except CalendarFetchError as exc:
        await session.commit()  # keep the error on the connection
        raise ValidationError(f"Could not read this calendar: {exc}") from exc
    out = (await _out(session, [conn]))[0]
    return CalendarSyncOut(
        connection=out, events_found=result.events, with_meeting_link=result.with_link
    )


@router.get("/events", response_model=list[CalendarEventOut])
async def list_events(
    session: SessionDep,
    user: CurrentUser,
    connection_id: str | None = None,
    include_past_h: int = Query(default=1, ge=0, le=168),
) -> list[CalendarEventOut]:
    stmt = (
        select(CalendarEvent)
        .join(CalendarConnection, CalendarConnection.id == CalendarEvent.connection_id)
        .where(
            CalendarConnection.user_id == user.id,
            CalendarEvent.ends_at > utcnow() - timedelta(hours=include_past_h),
        )
    )
    if connection_id:
        stmt = stmt.where(CalendarEvent.connection_id == connection_id)
    rows = await session.scalars(stmt.order_by(CalendarEvent.starts_at).limit(500))
    return [CalendarEventOut.model_validate(r) for r in rows.all()]


@router.post("/events/{event_id}/notetaker", response_model=CalendarEventOut)
async def send_notetaker(event_id: str, session: SessionDep, user: CurrentUser) -> CalendarEventOut:
    """Send the bot to one event now, whether or not the calendar auto-joins."""
    event = await session.get(CalendarEvent, event_id)
    conn = await session.get(CalendarConnection, event.connection_id) if event else None
    if event is None or conn is None or conn.user_id != user.id:
        raise NotFoundError("Event not found")
    if event.ends_at <= utcnow():
        raise ValidationError("This meeting has already ended")
    if event.status == CalendarEventStatus.scheduled.value:
        raise ConflictError("The notetaker is already scheduled for this meeting")
    if not event.meeting_url:
        raise ValidationError("No Google Meet, Teams or Zoom link was found in this event")
    await service.schedule_event_bot(session, event, conn, actor_user_id=user.id)
    if event.status == CalendarEventStatus.failed.value:
        await session.commit()
        raise ValidationError(event.error or "Could not schedule the notetaker")
    await session.flush()
    return CalendarEventOut.model_validate(event)
