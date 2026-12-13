"""Meeting capture API: send a bot to a meeting link, follow it, receive Attendee webhooks."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Header, Query, Request
from sqlalchemy import select

from meetmind.api.request_info import client_ip
from meetmind.api.schemas.capture import (
    BotMeetingOut,
    BotSessionListOut,
    BotSessionOut,
    CaptureBotCreate,
    CaptureStatusOut,
    ParticipantOut,
    WebhookAck,
)
from meetmind.audit.service import record_audit
from meetmind.auth.deps import CurrentUser, SessionDep, get_team_role
from meetmind.capture import service
from meetmind.capture.attendee import configuration_problem
from meetmind.capture.signatures import SIGNATURE_HEADER, verify_webhook
from meetmind.capture.urls import detect_meeting_url
from meetmind.core.errors import (
    AuthenticationError,
    ConflictError,
    MeetMindError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from meetmind.core.ids import new_id
from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import (
    BotSession,
    Meeting,
    MeetingParticipant,
    MeetingSource,
    MeetingStatus,
    Team,
    Visibility,
)
from meetmind.meetings.access import can_edit, can_view, visible_meetings_query

log = get_logger(__name__)
router = APIRouter(prefix="/capture", tags=["capture"])

PLATFORM_NAMES = {"meet": "Google Meet", "teams": "Microsoft Teams", "zoom": "Zoom"}
MAX_WEBHOOK_BYTES = 1 << 20


class WebhookNotConfiguredError(MeetMindError):
    status_code = 503
    code = "webhook_not_configured"


def _meeting_out(meeting: Meeting) -> BotMeetingOut:
    return BotMeetingOut(
        id=meeting.id,
        title=meeting.title,
        status=meeting.status,
        platform=meeting.platform,
        team_id=meeting.team_id,
        starts_at=meeting.starts_at,
        error=meeting.error,
    )


async def _bot_out(
    session: SessionDep, bot: BotSession, *, meeting: Meeting | None, with_participants: bool
) -> BotSessionOut:
    out = BotSessionOut.model_validate(bot)
    update: dict[str, object] = {"meeting": _meeting_out(meeting) if meeting else None}
    if with_participants:
        rows = await session.scalars(
            select(MeetingParticipant)
            .where(MeetingParticipant.meeting_id == bot.meeting_id)
            .order_by(MeetingParticipant.joined_at.nulls_last(), MeetingParticipant.display_name)
        )
        update["participants"] = [ParticipantOut.model_validate(p) for p in rows.all()]
    return out.model_copy(update=update)


async def _get_bot_for_view(
    session: SessionDep, user: CurrentUser, bot_id: str
) -> tuple[BotSession, Meeting]:
    bot = await session.get(BotSession, bot_id)
    if bot is None or bot.org_id != user.org_id:
        raise NotFoundError("Bot not found")
    meeting = await session.get(Meeting, bot.meeting_id)
    if meeting is None or not await can_view(session, user, meeting):
        raise NotFoundError("Bot not found")
    return bot, meeting


@router.get("/status", response_model=CaptureStatusOut)
async def capture_status(user: CurrentUser) -> CaptureStatusOut:
    status = service.capture_status()
    return CaptureStatusOut(
        configured=status.configured,
        reason=status.reason,
        webhook_configured=status.webhook_configured,
        webhook_reason=status.webhook_reason,
        webhook_url=status.webhook_url,
        bot_display_name=status.bot_display_name,
        sync_interval_s=status.sync_interval_s,
    )


@router.post("/bots", response_model=BotSessionOut, status_code=201)
async def create_bot(
    body: CaptureBotCreate, session: SessionDep, user: CurrentUser, request: Request
) -> BotSessionOut:
    problem = configuration_problem()
    if problem:
        raise ValidationError(f"Bot capture is not configured: {problem}")
    detected = detect_meeting_url(body.meeting_url)
    if detected is None:
        raise ValidationError(
            "That is not a Google Meet, Microsoft Teams or Zoom join link "
            "(examples: https://meet.google.com/abc-defg-hij, https://zoom.us/j/123456789)"
        )
    platform, normalized = detected
    existing = await service.find_active_bot(session, user.org_id, normalized)
    if existing is not None:
        raise ConflictError(
            f"A bot is already {existing.status.replace('_', ' ')} for this meeting link",
            details={"bot_id": existing.id, "meeting_id": existing.meeting_id},
        )

    visibility = body.visibility
    if body.team_id:
        team = await session.get(Team, body.team_id)
        if team is None or team.org_id != user.org_id:
            raise ValidationError("Unknown team")
        if not user.is_org_admin and await get_team_role(session, user, body.team_id) is None:
            raise PermissionDeniedError("You are not a member of that team")
    elif visibility == Visibility.team:
        visibility = Visibility.private

    starts = body.join_at or utcnow()
    title = body.title or f"{PLATFORM_NAMES[platform]} meeting {starts:%Y-%m-%d %H:%M} UTC"
    meeting = Meeting(
        id=new_id(),
        org_id=user.org_id,
        team_id=body.team_id,
        owner_user_id=user.id,
        title=title[:300],
        starts_at=starts,
        platform=platform,
        source=MeetingSource.bot,
        visibility=visibility,
        status=MeetingStatus.capturing,
    )
    session.add(meeting)
    await session.flush()
    bot = await service.schedule_bot(
        session,
        meeting=meeting,
        meeting_url=body.meeting_url,
        join_at=body.join_at,
        created_by_user_id=user.id,
    )
    record_audit(
        session,
        action="capture.bot_created",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={
            "bot_session_id": bot.id,
            "platform": platform,
            "status": bot.status,
            "join_at": body.join_at.isoformat() if body.join_at else None,
        },
    )
    await session.flush()
    return await _bot_out(session, bot, meeting=meeting, with_participants=False)


@router.get("/bots", response_model=BotSessionListOut)
async def list_bots(
    session: SessionDep,
    user: CurrentUser,
    active: Annotated[bool | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> BotSessionListOut:
    visible = visible_meetings_query(user).subquery()
    stmt = (
        select(BotSession, Meeting)
        .join(visible, visible.c.id == BotSession.meeting_id)
        .join(Meeting, Meeting.id == BotSession.meeting_id)
        .where(BotSession.org_id == user.org_id)
        .order_by(BotSession.created_at.desc())
        .limit(limit)
    )
    if active is not None:
        stmt = stmt.where(BotSession.is_active.is_(active))
    rows = (await session.execute(stmt)).all()
    return BotSessionListOut(
        items=[
            await _bot_out(session, bot, meeting=meeting, with_participants=False)
            for bot, meeting in rows
        ]
    )


@router.get("/bots/{bot_id}", response_model=BotSessionOut)
async def get_bot(bot_id: str, session: SessionDep, user: CurrentUser) -> BotSessionOut:
    bot, meeting = await _get_bot_for_view(session, user, bot_id)
    return await _bot_out(session, bot, meeting=meeting, with_participants=True)


@router.post("/bots/{bot_id}/leave", response_model=BotSessionOut)
async def leave_bot(
    bot_id: str, session: SessionDep, user: CurrentUser, request: Request
) -> BotSessionOut:
    bot, meeting = await _get_bot_for_view(session, user, bot_id)
    if not await can_edit(session, user, meeting):
        raise PermissionDeniedError("You cannot control this bot")
    await service.leave_bot(session, bot)
    record_audit(
        session,
        action="capture.bot_leave",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"bot_session_id": bot.id, "status": bot.status},
    )
    await session.flush()
    return await _bot_out(session, bot, meeting=meeting, with_participants=True)


@router.post("/attendee/webhook", response_model=WebhookAck)
async def attendee_webhook(
    request: Request,
    session: SessionDep,
    background: BackgroundTasks,
    signature: Annotated[str | None, Header(alias=SIGNATURE_HEADER)] = None,
) -> WebhookAck:
    """Attendee bot events. No user auth: authenticated by the HMAC signature only."""
    secret = get_settings().attendee_webhook_secret
    if not secret:
        raise WebhookNotConfiguredError("MM_ATTENDEE_WEBHOOK_SECRET is not set")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_WEBHOOK_BYTES:
        raise ValidationError("Webhook body too large")
    body = await request.body()
    if len(body) > MAX_WEBHOOK_BYTES:
        raise ValidationError("Webhook body too large")
    try:
        payload = verify_webhook(body, signature, secret)
    except AuthenticationError as exc:
        log.warning("capture.webhook_rejected", reason=exc.message, ip=client_ip(request))
        raise
    outcome = await service.handle_webhook(session, payload)
    if outcome.fetch_needed and outcome.bot_session_id:
        # Commit first so the background fetch sees the `ended` state.
        await session.commit()
        background.add_task(service.fetch_in_background, outcome.bot_session_id)
    return WebhookAck(duplicate=outcome.duplicate)
