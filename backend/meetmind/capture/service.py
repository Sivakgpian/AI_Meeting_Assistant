"""Bot lifecycle: schedule, follow state (webhooks or polling), fetch the recording, hand the
meeting to the processing pipeline.

Contract (shared with Phase 7 calendar auto-join):
    async schedule_bot(session, *, meeting, meeting_url, join_at, created_by_user_id) -> BotSession

State changes arrive as signed webhooks (`handle_webhook`) or, when Attendee cannot reach the
API, through `sync_active_bots` which the worker runs every `MM_CAPTURE_SYNC_INTERVAL_S` and the
CLI runs as `meetmind capture sync`. Both paths call the same `apply_provider_state`, and the
recording is fetched exactly once (row lock + `recording_fetched_at`).
"""

from __future__ import annotations

import posixpath
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.audit.service import record_audit
from meetmind.capture.attendee import (
    AttendeeClient,
    AttendeeError,
    AttendeeRejectedError,
    AttendeeUnavailableError,
    configuration_problem,
    get_attendee_client,
)
from meetmind.capture.urls import detect_meeting_url
from meetmind.core.errors import ConflictError, ValidationError
from meetmind.core.ids import new_id
from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import (
    BotSession,
    BotStatus,
    CaptureEvent,
    CaptureSpeechEvent,
    Meeting,
    MeetingParticipant,
    MeetingSource,
    MeetingStatus,
    Recording,
    RecordingKind,
)
from meetmind.jobs import queue
from meetmind.storage import get_storage
from meetmind.storage.factory import meeting_prefix

log = get_logger(__name__)

PROVIDER = "attendee"
# Bots joining later than this are only recorded; the sync loop creates them at Attendee
# shortly before the join time (Attendee itself launches scheduled bots ~5 min early).
CREATE_LEAD = timedelta(minutes=15)
# Give up creating a bot at an unreachable Attendee this long after its join time.
CREATE_GRACE = timedelta(minutes=15)
MAX_FETCH_ATTEMPTS = 5
# Attendee reports `ended` before the recording file is always visible; a recording that is
# still missing this long after the end is treated as "no recording".
RECORDING_WAIT = timedelta(minutes=10)

# Attendee bot state (API code) -> MeetMind status.
STATE_MAP: dict[str, BotStatus] = {
    "scheduled": BotStatus.scheduled,
    "staged": BotStatus.joining,
    "ready": BotStatus.joining,
    "joining": BotStatus.joining,
    "waiting_room": BotStatus.joining,
    "connecting": BotStatus.joining,
    "joined_not_recording": BotStatus.in_meeting,
    "joined_recording_paused": BotStatus.in_meeting,
    "joined_recording_permission_denied": BotStatus.in_meeting,
    "joining_breakout_room": BotStatus.in_meeting,
    "leaving_breakout_room": BotStatus.in_meeting,
    "connected": BotStatus.in_meeting,
    "joined_recording": BotStatus.recording,
    "leaving": BotStatus.leaving,
    "disconnecting": BotStatus.leaving,
    "post_processing": BotStatus.processing,
    "ended": BotStatus.ended,
    "fatal_error": BotStatus.failed,
    "data_deleted": BotStatus.failed,
}
LIVE_STATUSES = frozenset(
    {
        BotStatus.joining,
        BotStatus.in_meeting,
        BotStatus.recording,
        BotStatus.leaving,
        BotStatus.processing,
    }
)
FINAL_STATUSES = frozenset({BotStatus.completed, BotStatus.failed, BotStatus.cancelled})

# Attendee event sub types (bots/models.py BotEventSubTypes) -> readable reasons.
REASONS: dict[str, str] = {
    "meeting_not_started_waiting_for_host": "The meeting had not started (waiting for the host)",
    "zoom_authorization_failed": "Zoom rejected the bot's credentials",
    "unpublished_zoom_app": "The Zoom app is unpublished; it can only join its owner's meetings",
    "request_to_join_denied": "The host denied the bot's request to join",
    "meeting_not_found": "The meeting link does not exist",
    "waiting_room_timeout_exceeded": "Nobody admitted the bot from the waiting room",
    "login_required": "The meeting only admits signed-in users; the bot needs a login",
    "bot_login_attempt_failed": "The bot could not sign in to the meeting platform",
    "unable_to_connect_to_meeting": "The bot could not connect to the meeting",
    "host_denied_permission": "The host denied recording permission",
    "request_timed_out": "The recording permission request timed out",
    "host_client_cannot_grant_permission": "The host's client cannot grant recording permission",
    "blocked_by_captcha": "The meeting platform blocked the bot with a captcha",
    "zoom_app_cannot_join_anonymously": "Zoom requires a signed-in bot for this meeting",
    "meeting_ended_before_bot_joined": "The meeting ended before the bot joined",
    "leave_requested_before_bot_joined": "The bot was asked to leave before it joined",
    "authorized_user_not_in_meeting_timeout_exceeded": "No authorized user joined the meeting",
    "heartbeat_timeout": "The bot process stopped responding",
    "process_terminated": "The bot process was terminated",
    "bot_not_launched": "Attendee could not launch the bot",
    "attendee_internal_error": "Attendee reported an internal error",
    "global_runtime_timeout": "The bot reached Attendee's maximum runtime",
    "out_of_credits": "The Attendee project is out of credits",
}


def consent_notice_for(bot_name: str) -> str:
    return (
        f'Recorded by the meeting bot "{bot_name}". The bot joined the call under this name, '
        "so every participant could see that the meeting was being recorded."
    )


@dataclass(slots=True)
class CaptureStatus:
    configured: bool
    reason: str | None
    webhook_configured: bool
    webhook_reason: str | None
    webhook_url: str | None
    bot_display_name: str
    sync_interval_s: int


def capture_status() -> CaptureStatus:
    s = get_settings()
    problem = configuration_problem(s)
    webhook_reason: str | None = None
    if not s.attendee_webhook_secret:
        webhook_reason = "MM_ATTENDEE_WEBHOOK_SECRET is not set; webhooks are rejected"
    else:
        from meetmind.capture.signatures import WebhookSecretError, decode_secret

        try:
            decode_secret(s.attendee_webhook_secret)
        except WebhookSecretError as exc:
            webhook_reason = exc.message
    return CaptureStatus(
        configured=problem is None,
        reason=problem,
        webhook_configured=webhook_reason is None,
        webhook_reason=webhook_reason,
        webhook_url=s.attendee_webhook_url,
        bot_display_name=s.bot_display_name,
        sync_interval_s=s.capture_sync_interval_s,
    )


def _reason(event_type: str | None, sub_type: str | None, default: str) -> str:
    if sub_type and sub_type in REASONS:
        return REASONS[sub_type]
    if sub_type or event_type:
        return f"{default} ({sub_type or event_type})"
    return default


def _ms_to_dt(ms: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


# --------------------------------------------------------------------------- scheduling


async def find_active_bot(
    session: AsyncSession, org_id: str, normalized_url: str
) -> BotSession | None:
    return await session.scalar(
        select(BotSession).where(
            BotSession.org_id == org_id,
            BotSession.normalized_url == normalized_url,
            BotSession.is_active.is_(True),
        )
    )


async def schedule_bot(
    session: AsyncSession,
    *,
    meeting: Meeting,
    meeting_url: str,
    join_at: datetime | None,
    created_by_user_id: str | None,
) -> BotSession:
    """Create the Attendee bot for `meeting` now, or record it as scheduled when it joins later
    than CREATE_LEAD (the sync loop creates it in time). Raises ValidationError when capture is
    not configured or the link is not a supported meeting link, ConflictError when a bot is
    already active for the same meeting link in this organization."""
    settings = get_settings()
    problem = configuration_problem(settings)
    if problem:
        raise ValidationError(f"Bot capture is not configured: {problem}")
    detected = detect_meeting_url(meeting_url)
    if detected is None:
        raise ValidationError(
            "That is not a Google Meet, Microsoft Teams or Zoom join link "
            "(examples: https://meet.google.com/abc-defg-hij, https://zoom.us/j/123456789)"
        )
    platform, normalized = detected
    existing = await find_active_bot(session, meeting.org_id, normalized)
    if existing is not None:
        raise ConflictError(
            f"A bot is already {existing.status.replace('_', ' ')} for this meeting link",
            details={"bot_id": existing.id, "meeting_id": existing.meeting_id},
        )

    now = utcnow()
    join_at = _as_utc(join_at) if join_at else None
    bot = BotSession(
        id=new_id(),
        org_id=meeting.org_id,
        meeting_id=meeting.id,
        provider=PROVIDER,
        meeting_url=meeting_url.strip()[:4000],
        normalized_url=normalized,
        platform=platform,
        status=BotStatus.scheduled,
        is_active=True,
        join_at=join_at,
        bot_name=settings.bot_display_name,
        created_by_user_id=created_by_user_id,
    )
    try:
        async with session.begin_nested():
            session.add(bot)
            await session.flush()
    except IntegrityError as exc:
        raise ConflictError("A bot is already active for this meeting link") from exc

    meeting.platform = platform
    meeting.source = MeetingSource.bot
    meeting.consent_notice = consent_notice_for(bot.bot_name)
    later = join_at is not None and join_at > now + timedelta(minutes=1)
    meeting.status = MeetingStatus.scheduled if later else MeetingStatus.capturing
    if join_at is not None:
        meeting.starts_at = join_at

    if join_at is not None and join_at > now + CREATE_LEAD:
        await session.flush()
        return bot
    async with get_attendee_client(settings) as client:
        await create_remote_bot(session, bot, client, raise_rejection=True)
    await session.flush()
    return bot


async def create_remote_bot(
    session: AsyncSession,
    bot: BotSession,
    client: AttendeeClient,
    *,
    raise_rejection: bool = False,
    now: datetime | None = None,
) -> None:
    """Create the bot at Attendee. Unreachable Attendee: keep it scheduled and retry from the
    sync loop until CREATE_GRACE after the join time. Rejection: fail (or raise for the API)."""
    settings = get_settings()
    now = now or utcnow()
    join_at = bot.join_at if bot.join_at and bot.join_at > now + timedelta(minutes=1) else None
    bot.create_attempts += 1
    try:
        data = await client.create_bot(
            meeting_url=bot.normalized_url,
            bot_name=bot.bot_name,
            join_at=join_at,
            metadata={
                "meetmind_bot_session_id": bot.id,
                "meetmind_meeting_id": bot.meeting_id,
                "meetmind_org_id": bot.org_id,
            },
            deduplication_key=f"meetmind-{bot.id}",
            webhook_url=settings.attendee_webhook_url,
        )
    except AttendeeRejectedError as exc:
        if raise_rejection:
            raise ValidationError(exc.message) from exc
        await _fail(session, bot, exc.message)
        return
    except AttendeeError as exc:
        deadline = (bot.join_at or bot.created_at or now) + CREATE_GRACE
        if now > _as_utc(deadline):
            await _fail(session, bot, f"Could not create the bot: {exc.message}")
        else:
            bot.error = f"{exc.message}; retrying"
        log.warning("capture.create_failed", bot_session_id=bot.id, error=exc.message)
        return
    external_id = str(data.get("id") or "")
    if not external_id:
        await _fail(session, bot, "Attendee did not return a bot id")
        return
    bot.external_id = external_id
    bot.error = None
    state = str(data.get("state") or "")
    await apply_provider_state(session, bot, state, source="create", now=now)


# --------------------------------------------------------------------------- state handling


async def _fail(session: AsyncSession, bot: BotSession, reason: str) -> None:
    bot.status = BotStatus.failed
    bot.is_active = False
    bot.error = reason[:2000]
    meeting = await session.get(Meeting, bot.meeting_id)
    if meeting is not None and meeting.status in (
        MeetingStatus.scheduled,
        MeetingStatus.capturing,
    ):
        meeting.status = MeetingStatus.failed
        meeting.error = f"Capture failed: {reason}"[:2000]
    log.info("capture.bot_failed", bot_session_id=bot.id, reason=reason)


async def apply_provider_state(
    session: AsyncSession,
    bot: BotSession,
    state: str,
    *,
    event_type: str | None = None,
    sub_type: str | None = None,
    source: str = "webhook",
    now: datetime | None = None,
) -> bool:
    """Apply an Attendee state. Returns True when the recording should now be fetched."""
    now = now or utcnow()
    if not state:
        return False
    bot.provider_state = state[:50]
    bot.last_synced_at = now
    if bot.status in FINAL_STATUSES:
        return False  # completed/failed/cancelled never regress
    target = STATE_MAP.get(state)
    if target is None:
        log.info("capture.unknown_state", bot_session_id=bot.id, state=state)
        return False
    if state == "fatal_error":
        await _fail(session, bot, _reason(event_type, sub_type, "The bot hit a fatal error"))
        return False
    if state == "data_deleted":
        await _fail(session, bot, "Attendee deleted the bot data before MeetMind stored it")
        return False

    bot.status = target
    meeting = await session.get(Meeting, bot.meeting_id)
    if target in LIVE_STATUSES and meeting is not None:
        if meeting.status in (MeetingStatus.scheduled, MeetingStatus.capturing):
            meeting.status = MeetingStatus.capturing
    if state == "joined_recording_permission_denied":
        bot.error = _reason(event_type, sub_type, "Recording permission was denied")
    elif target == BotStatus.recording:
        bot.error = None
    if target == BotStatus.ended:
        bot.ended_at = bot.ended_at or now
        if sub_type and sub_type in REASONS and not bot.error:
            bot.error = REASONS[sub_type]  # kept as the reason if no recording turns up
        return bot.recording_fetched_at is None
    return False


# --------------------------------------------------------------------------- participants


async def upsert_participant(
    session: AsyncSession,
    bot: BotSession,
    *,
    participant_uuid: str,
    name: str | None,
    user_uuid: str | None = None,
    is_host: bool | None = None,
    joined_at: datetime | None = None,
    left_at: datetime | None = None,
) -> str:
    excluded = pg_insert(MeetingParticipant).excluded
    values: dict[str, Any] = {
        "id": new_id(),
        "meeting_id": bot.meeting_id,
        "bot_session_id": bot.id,
        "display_name": (name or "Unknown participant")[:300],
        "platform_participant_id": participant_uuid[:200],
        "platform_user_id": user_uuid[:200] if user_uuid else None,
        "is_host": bool(is_host),
        "joined_at": joined_at,
        "left_at": left_at,
    }
    set_: dict[str, Any] = {
        "joined_at": func.least(MeetingParticipant.joined_at, excluded.joined_at),
        "left_at": func.greatest(MeetingParticipant.left_at, excluded.left_at),
        "updated_at": func.now(),
    }
    if name:
        set_["display_name"] = excluded.display_name
    if user_uuid:
        set_["platform_user_id"] = excluded.platform_user_id
    if is_host is not None:
        set_["is_host"] = excluded.is_host
    stmt = (
        pg_insert(MeetingParticipant)
        .values(**values)
        .on_conflict_do_update(constraint="uq_meeting_participant_platform_id", set_=set_)
        .returning(MeetingParticipant.id)
    )
    participant_id = await session.scalar(stmt)
    assert participant_id is not None
    return participant_id


async def record_participant_event(
    session: AsyncSession, bot: BotSession, event: dict[str, Any]
) -> None:
    """Apply one Attendee participant event (join/leave/speech_start/speech_stop/...)."""
    participant_uuid = str(event.get("participant_uuid") or "")
    if not participant_uuid:
        return
    event_type = str(event.get("event_type") or "")
    at = _ms_to_dt(event.get("timestamp_ms"))
    is_host = event.get("participant_is_host")
    participant_id = await upsert_participant(
        session,
        bot,
        participant_uuid=participant_uuid,
        name=event.get("participant_name"),
        user_uuid=event.get("participant_user_uuid"),
        is_host=bool(is_host) if isinstance(is_host, bool) else None,
        joined_at=at if event_type == "join" else None,
        left_at=at if event_type == "leave" else None,
    )
    if event_type not in ("speech_start", "speech_stop"):
        return
    try:
        timestamp_ms = int(event.get("timestamp_ms") or 0)
    except (TypeError, ValueError):
        return
    external_id = str(event.get("id") or f"{participant_uuid}:{event_type}:{timestamp_ms}")
    offset = (
        round((timestamp_ms - bot.recording_started_ms) / 1000, 3)
        if bot.recording_started_ms
        else None
    )
    inserted = await session.scalar(
        pg_insert(CaptureSpeechEvent)
        .values(
            id=new_id(),
            meeting_id=bot.meeting_id,
            bot_session_id=bot.id,
            participant_id=participant_id,
            external_id=external_id[:100],
            platform_participant_id=participant_uuid[:200],
            participant_name=str(event.get("participant_name") or "Unknown participant")[:300],
            event_type=event_type,
            timestamp_ms=timestamp_ms,
            offset_s=offset,
        )
        .on_conflict_do_nothing(constraint="uq_speech_event_external")
        .returning(CaptureSpeechEvent.id)
    )
    if inserted is not None and event_type == "speech_start":
        await session.execute(
            update(MeetingParticipant)
            .where(MeetingParticipant.id == participant_id)
            .values(speech_events=MeetingParticipant.speech_events + 1)
        )


# --------------------------------------------------------------------------- webhooks


@dataclass(slots=True)
class WebhookOutcome:
    duplicate: bool = False
    bot_session_id: str | None = None
    fetch_needed: bool = False
    trigger: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


async def handle_webhook(session: AsyncSession, payload: dict[str, Any]) -> WebhookOutcome:
    """Record and apply one verified webhook. Idempotent on Attendee's `idempotency_key`."""
    trigger = str(payload.get("trigger") or "unknown")[:80]
    idempotency_key = payload.get("idempotency_key")
    external_bot_id = str(payload.get("bot_id") or "") or None
    bot: BotSession | None = None
    if external_bot_id:
        bot = await session.scalar(
            select(BotSession).where(
                BotSession.provider == PROVIDER, BotSession.external_id == external_bot_id
            )
        )
    if bot is None and external_bot_id:
        # The create response may have been lost (timeout) although Attendee created the bot.
        # The signed payload carries the metadata MeetMind sent at creation; adopt the bot id.
        metadata = payload.get("bot_metadata")
        session_id = metadata.get("meetmind_bot_session_id") if isinstance(metadata, dict) else None
        if isinstance(session_id, str) and session_id:
            candidate = await session.get(BotSession, session_id)
            if (
                candidate is not None
                and candidate.provider == PROVIDER
                and candidate.external_id is None
                and candidate.is_active
            ):
                candidate.external_id = external_bot_id[:100]
                candidate.error = None
                bot = candidate
    event_id = await session.scalar(
        pg_insert(CaptureEvent)
        .values(
            id=new_id(),
            bot_session_id=bot.id if bot else None,
            source="webhook",
            event_type=trigger,
            idempotency_key=str(idempotency_key)[:100] if idempotency_key else None,
            external_bot_id=external_bot_id,
            payload=payload,
        )
        .on_conflict_do_nothing(
            index_elements=["idempotency_key"],
            index_where=CaptureEvent.idempotency_key.is_not(None),
        )
        .returning(CaptureEvent.id)
    )
    outcome = WebhookOutcome(trigger=trigger, bot_session_id=bot.id if bot else None)
    if event_id is None:
        outcome.duplicate = True
        return outcome
    if bot is None:
        log.info("capture.webhook_unknown_bot", trigger=trigger, external_bot_id=external_bot_id)
        return outcome
    data = payload.get("data")
    if not isinstance(data, dict):
        return outcome
    if trigger == "bot.state_change":
        outcome.fetch_needed = await apply_provider_state(
            session,
            bot,
            str(data.get("new_state") or ""),
            event_type=data.get("event_type"),
            sub_type=data.get("event_sub_type"),
            source="webhook",
        )
    elif trigger.startswith("participant_events."):
        await record_participant_event(session, bot, data)
    return outcome


# --------------------------------------------------------------------------- recording fetch


def _recording_suffix(url: str) -> str:
    ext = posixpath.splitext(urlsplit(url).path)[1].lower()
    return ext if ext in _MIME else ".mp3"


_MIME = {
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
    ".webm": "audio/webm",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
}


async def _backfill_participants(
    session: AsyncSession, bot: BotSession, client: AttendeeClient
) -> None:
    """Webhooks may never have reached us (dev setups): pull participants and their events."""
    assert bot.external_id is not None
    try:
        for p in await client.list_participants(bot.external_id):
            uuid = str(p.get("uuid") or "")
            if uuid:
                await upsert_participant(
                    session,
                    bot,
                    participant_uuid=uuid,
                    name=p.get("name"),
                    user_uuid=p.get("user_uuid"),
                    is_host=p.get("is_host") if isinstance(p.get("is_host"), bool) else None,
                )
        for event in await client.list_participant_events(bot.external_id):
            await record_participant_event(session, bot, event)
    except AttendeeError as exc:
        log.warning(
            "capture.participants_backfill_failed", bot_session_id=bot.id, error=exc.message
        )


async def fetch_recording(
    session: AsyncSession, bot_id: str, client: AttendeeClient, *, now: datetime | None = None
) -> bool:
    """Download the finished recording into storage as the meeting's original recording and
    queue processing. Commits. Returns True when the recording was stored by this call."""
    now = now or utcnow()
    bot = await session.scalar(
        select(BotSession).where(BotSession.id == bot_id).with_for_update(skip_locked=True)
    )
    if bot is None or bot.external_id is None:
        await session.commit()
        return False  # unknown, or another process is fetching it right now
    if bot.recording_fetched_at is not None or bot.status != BotStatus.ended:
        await session.commit()
        return False
    meeting = await session.get(Meeting, bot.meeting_id)
    if meeting is None:
        await session.commit()
        return False
    existing = await session.scalar(
        select(Recording.id).where(
            Recording.meeting_id == meeting.id, Recording.kind == RecordingKind.original
        )
    )
    if existing:
        bot.recording_fetched_at = bot.recording_fetched_at or now
        bot.status = BotStatus.completed
        bot.is_active = False
        await session.commit()
        return False

    settings = get_settings()
    storage = get_storage()
    stored_key: str | None = None
    try:
        info = await client.get_recording(bot.external_id)
        if info is None:
            ended_at = _as_utc(bot.ended_at) if bot.ended_at else now
            if now - ended_at >= RECORDING_WAIT:
                await _fail(session, bot, bot.error or "The bot ended without a recording")
            # else: Attendee may still be finalising the file; the next sync tries again.
            await session.commit()
            return False
        url = str(info["url"])
        start_ms = info.get("start_timestamp_ms")
        suffix = _recording_suffix(url)
        key = f"{meeting_prefix(meeting.org_id, meeting.id)}/original{suffix}"

        async def chunks() -> AsyncIterator[bytes]:
            async for chunk in client.stream_recording(url, max_bytes=settings.max_upload_bytes):
                yield chunk

        stored = await storage.put_stream(key, chunks(), content_type=_MIME[suffix])
        stored_key = stored.key
        if stored.size_bytes == 0:
            raise AttendeeError("Attendee returned an empty recording")
    except Exception as exc:  # noqa: BLE001 - any failure (Attendee, network, storage) counts
        # as a failed attempt, so a persistent storage error ends in `failed` instead of
        # retrying forever.
        message = getattr(exc, "message", None) or f"{type(exc).__name__}: {exc}"[:500]
        if stored_key:
            try:
                storage.delete(stored_key)
            except Exception:  # noqa: BLE001 - best effort cleanup
                log.warning("capture.cleanup_failed", key=stored_key)
        bot.fetch_attempts += 1
        if bot.fetch_attempts >= MAX_FETCH_ATTEMPTS:
            await _fail(session, bot, f"Could not download the recording: {message}")
        else:
            bot.error = f"Recording download failed (attempt {bot.fetch_attempts}): {message}"
        log.warning("capture.fetch_failed", bot_session_id=bot.id, error=message)
        await session.commit()
        return False

    if isinstance(start_ms, int | float) and start_ms > 0:
        bot.recording_started_ms = int(start_ms)
        started = _ms_to_dt(start_ms)
        if started is not None:
            meeting.starts_at = started
        await session.execute(
            update(CaptureSpeechEvent)
            .where(CaptureSpeechEvent.bot_session_id == bot.id)
            .values(offset_s=(CaptureSpeechEvent.timestamp_ms - int(start_ms)) / 1000.0)
        )
    session.add(
        Recording(
            meeting_id=meeting.id,
            kind=RecordingKind.original,
            storage_key=stored.key,
            original_filename=f"attendee-{bot.external_id}{suffix}",
            mime=_MIME[suffix],
            size_bytes=stored.size_bytes,
            checksum_sha256=stored.sha256,
            channel_map={"mode": "mixed"},
        )
    )
    await _backfill_participants(session, bot, client)
    meeting.consent_notice = consent_notice_for(bot.bot_name)
    bot.recording_fetched_at = now
    bot.status = BotStatus.completed
    bot.is_active = False
    bot.error = None
    job = await queue.enqueue(session, meeting=meeting, created_by_user_id=bot.created_by_user_id)
    record_audit(
        session,
        action="capture.recording_stored",
        org_id=meeting.org_id,
        actor_user_id=None,
        target_type="meeting",
        target_id=meeting.id,
        meta={
            "bot_session_id": bot.id,
            "external_bot_id": bot.external_id,
            "size_bytes": stored.size_bytes,
            "job_id": job.id,
        },
    )
    await session.commit()
    log.info("capture.recording_stored", bot_session_id=bot.id, meeting_id=meeting.id)

    if settings.attendee_delete_after_fetch:
        # Only after the commit: MeetMind's copy is durable before Attendee's is removed.
        try:
            await client.delete_data(bot.external_id)
            session.add(
                CaptureEvent(
                    bot_session_id=bot.id,
                    source="meetmind",
                    event_type="attendee.data_deleted",
                    external_bot_id=bot.external_id,
                    payload={"reason": "recording stored in MeetMind"},
                )
            )
            await session.commit()
        except AttendeeError as exc:
            log.warning("capture.delete_data_failed", bot_session_id=bot.id, error=exc.message)
    return True


async def fetch_in_background(bot_id: str) -> None:
    """Fetch with a fresh session (FastAPI background task after a webhook)."""
    from meetmind.db.session import get_session_factory

    try:
        async with get_session_factory()() as session, get_attendee_client() as client:
            await fetch_recording(session, bot_id, client)
    except Exception:  # noqa: BLE001 - the sync loop retries; never crash the API task
        log.exception("capture.background_fetch_failed", bot_session_id=bot_id)


# --------------------------------------------------------------------------- leave / sync


async def leave_bot(session: AsyncSession, bot: BotSession) -> None:
    """Make the bot leave (or cancel it before it joins)."""
    if not bot.is_active or bot.status in (
        BotStatus.leaving,
        BotStatus.processing,
        BotStatus.ended,
    ):
        raise ConflictError(f"The bot is already {bot.status.replace('_', ' ')}")
    if bot.external_id is None:
        bot.status = BotStatus.cancelled
        bot.is_active = False
        bot.error = "Cancelled before the bot joined"
        meeting = await session.get(Meeting, bot.meeting_id)
        if meeting is not None and meeting.status in (
            MeetingStatus.scheduled,
            MeetingStatus.capturing,
        ):
            meeting.status = MeetingStatus.failed
            meeting.error = "Capture cancelled before the bot joined"
        return
    async with get_attendee_client() as client:
        if bot.status == BotStatus.scheduled:
            await client.delete_bot(bot.external_id)
            bot.status = BotStatus.cancelled
            bot.is_active = False
            bot.error = "Cancelled before the bot joined"
            meeting = await session.get(Meeting, bot.meeting_id)
            if meeting is not None and meeting.status in (
                MeetingStatus.scheduled,
                MeetingStatus.capturing,
            ):
                meeting.status = MeetingStatus.failed
                meeting.error = "Capture cancelled before the bot joined"
            return
        data = await client.leave(bot.external_id)
    state = str(data.get("state") or "")
    await apply_provider_state(session, bot, state, source="leave")
    if bot.status not in (BotStatus.ended, BotStatus.processing, BotStatus.failed):
        bot.status = BotStatus.leaving


def _last_event(data: dict[str, Any]) -> tuple[str | None, str | None]:
    events = data.get("events")
    if isinstance(events, list) and events:
        last = events[-1]
        if isinstance(last, dict):
            return last.get("type"), last.get("sub_type")
    return None, None


async def sync_bot(
    session: AsyncSession, bot: BotSession, client: AttendeeClient, *, now: datetime | None = None
) -> bool:
    """Poll one bot. Returns True when the recording should be fetched."""
    now = now or utcnow()
    if bot.external_id is None:
        due = bot.join_at is None or _as_utc(bot.join_at) <= now + CREATE_LEAD
        if due:
            await create_remote_bot(session, bot, client, now=now)
        return False
    if bot.status == BotStatus.ended:
        return bot.recording_fetched_at is None
    try:
        data = await client.get_bot(bot.external_id)
    except AttendeeRejectedError as exc:
        await _fail(session, bot, f"Attendee no longer knows this bot: {exc.message}")
        return False
    state = str(data.get("state") or "")
    event_type, sub_type = _last_event(data)
    if state and state != bot.provider_state:
        session.add(
            CaptureEvent(
                bot_session_id=bot.id,
                source="poll",
                event_type="bot.state_change",
                external_bot_id=bot.external_id,
                payload={
                    "new_state": state,
                    "old_state": bot.provider_state,
                    "event_type": event_type,
                    "event_sub_type": sub_type,
                },
            )
        )
    return await apply_provider_state(
        session, bot, state, event_type=event_type, sub_type=sub_type, source="poll", now=now
    )


@dataclass(slots=True)
class SyncResult:
    checked: int = 0
    fetched: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)


async def sync_active_bots(*, now: datetime | None = None) -> SyncResult:
    """Poll every active bot at Attendee and fetch finished recordings (webhook fallback)."""
    from meetmind.db.session import get_session_factory

    result = SyncResult()
    factory = get_session_factory()
    async with factory() as session:
        ids = list(
            (
                await session.scalars(
                    select(BotSession.id)
                    .where(BotSession.is_active.is_(True), BotSession.provider == PROVIDER)
                    .order_by(BotSession.created_at)
                )
            ).all()
        )
    if not ids:
        return result
    async with get_attendee_client() as client:
        for bot_id in ids:
            result.checked += 1
            fetch = False
            try:
                async with factory() as session:
                    bot = await session.get(BotSession, bot_id)
                    if bot is None or not bot.is_active:
                        continue
                    fetch = await sync_bot(session, bot, client, now=now)
                    if bot.status == BotStatus.failed:
                        result.failed += 1
                    await session.commit()
                if fetch:
                    async with factory() as session:
                        if await fetch_recording(session, bot_id, client, now=now):
                            result.fetched += 1
            except AttendeeError as exc:
                result.errors.append(f"{bot_id}: {exc.message}")
                log.warning("capture.sync_failed", bot_session_id=bot_id, error=exc.message)
                if isinstance(exc, AttendeeUnavailableError):
                    break  # the server is down; do not hammer it for every bot
            except Exception as exc:  # noqa: BLE001 - one broken bot must not stop the others
                result.errors.append(f"{bot_id}: {type(exc).__name__}")
                log.exception("capture.sync_bot_crashed", bot_session_id=bot_id)
    return result
