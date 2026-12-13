"""Share links: creation, lookup by token, and the read-only meeting view they expose.

Tokens are 32 random bytes (URL-safe), stored only as SHA-256. A link always expires (at most
30 days), can be revoked, and exposes exactly the parts chosen at creation (notes, transcript,
audio). Audio is delivered through the same HMAC-signed streaming links the app uses.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from meetmind.api.schemas.enterprise import (
    SharedActionItem,
    SharedAudio,
    SharedMeetingOut,
    SharedSegment,
    SharedSpeaker,
)
from meetmind.core.crypto import hash_token, random_token
from meetmind.core.errors import NotFoundError, ValidationError
from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import (
    ActionItem,
    Meeting,
    MeetingIntelligence,
    Organization,
    Recording,
    RecordingKind,
    ShareLink,
    TranscriptSegment,
    TranscriptVersion,
)
from meetmind.meetings import speakers as speaker_service
from meetmind.meetings.audio_links import sign_audio_link
from meetmind.storage import get_storage

log = get_logger(__name__)

MAX_SHARE_DAYS = 30
SHARE_AUDIO_TTL_S = 4 * 3600  # long enough to listen to a meeting, capped by link expiry


@dataclass(frozen=True)
class CreatedShare:
    link: ShareLink
    token: str

    @property
    def url(self) -> str:
        return f"{get_settings().base_url.rstrip('/')}/share/{self.token}"


async def create_share(
    session: AsyncSession,
    *,
    meeting: Meeting,
    created_by_user_id: str,
    expires_in_days: int,
    include_transcript: bool,
    include_notes: bool,
    include_audio: bool,
) -> CreatedShare:
    if not 1 <= expires_in_days <= MAX_SHARE_DAYS:
        raise ValidationError(f"Share links expire after 1 to {MAX_SHARE_DAYS} days")
    if not (include_transcript or include_notes or include_audio):
        raise ValidationError("Choose at least one of notes, transcript or audio")
    token = random_token(32)
    link = ShareLink(
        org_id=meeting.org_id,
        meeting_id=meeting.id,
        token_hash=hash_token(token),
        created_by_user_id=created_by_user_id,
        expires_at=utcnow() + timedelta(days=expires_in_days),
        include_transcript=include_transcript,
        include_notes=include_notes,
        include_audio=include_audio,
    )
    session.add(link)
    await session.flush()
    return CreatedShare(link=link, token=token)


def share_is_active(link: ShareLink) -> bool:
    return link.revoked_at is None and link.expires_at > utcnow()


async def resolve_share(session: AsyncSession, token: str) -> ShareLink:
    """Active link for a token, counted as one view. One error message for every failure so
    the endpoint does not reveal whether a token ever existed."""
    if not token or len(token) > 200:
        raise NotFoundError("This link is invalid, expired or was revoked")
    link = await session.scalar(select(ShareLink).where(ShareLink.token_hash == hash_token(token)))
    if link is None or not share_is_active(link):
        raise NotFoundError("This link is invalid, expired or was revoked")
    await session.execute(
        update(ShareLink)
        .where(ShareLink.id == link.id)
        .values(view_count=ShareLink.view_count + 1, last_viewed_at=utcnow())
    )
    return link


async def shared_meeting_view(session: AsyncSession, link: ShareLink) -> SharedMeetingOut:
    meeting = await session.get(Meeting, link.meeting_id)
    if meeting is None:
        raise NotFoundError("This link is invalid, expired or was revoked")
    org = await session.get(Organization, meeting.org_id)
    out = SharedMeetingOut(
        title=meeting.title,
        starts_at=meeting.starts_at,
        duration_s=meeting.duration_s,
        platform=meeting.platform,
        org_name=org.name if org else "",
        expires_at=link.expires_at,
        include_transcript=link.include_transcript,
        include_notes=link.include_notes,
        include_audio=link.include_audio,
    )
    resolved = await speaker_service.load_speakers(session, meeting.id)

    def speaker_name(key: str | None) -> str | None:
        row = resolved.by_key.get(key or "")
        return row.display_name if row else None

    if link.include_notes:
        intel = await session.scalar(
            select(MeetingIntelligence).where(
                MeetingIntelligence.meeting_id == meeting.id,
                MeetingIntelligence.is_current.is_(True),
            )
        )
        if intel is not None and intel.status == "ok":
            out.notes = intel.payload
            items = await session.scalars(
                select(ActionItem)
                .where(ActionItem.intelligence_id == intel.id, ActionItem.status != "dismissed")
                .order_by(ActionItem.idx)
            )
            out.action_items = [
                SharedActionItem(
                    text=i.text,
                    owner=i.owner_name,
                    due=i.due_date.isoformat() if i.due_date else i.due_text,
                    status=i.status,
                    start_s=i.evidence_start_s,
                )
                for i in items.all()
            ]

    if link.include_transcript:
        version_id = await session.scalar(
            select(TranscriptVersion.id).where(
                TranscriptVersion.meeting_id == meeting.id,
                TranscriptVersion.is_current.is_(True),
            )
        )
        if version_id:
            segments = await session.scalars(
                select(TranscriptSegment)
                .where(TranscriptSegment.version_id == version_id)
                .order_by(TranscriptSegment.idx)
            )
            out.segments = [
                SharedSegment(
                    start_s=s.start_s,
                    end_s=s.end_s,
                    text=s.text,
                    speaker=speaker_name(s.speaker_key),
                )
                for s in segments.all()
            ]

    if link.include_notes or link.include_transcript:
        seen: set[str] = set()
        for row in resolved.rows:
            target = resolved.by_key.get(row.key)
            if target is None or target.id in seen:
                continue
            seen.add(target.id)
            out.speakers.append(
                SharedSpeaker(
                    key=target.key, name=target.display_name, color_index=target.color_index
                )
            )

    if link.include_audio:
        out.audio, out.peaks = await _shared_audio(session, meeting, link)
    return out


async def _shared_audio(
    session: AsyncSession, meeting: Meeting, link: ShareLink
) -> tuple[SharedAudio | None, dict[str, Any] | None]:
    recording = await session.scalar(
        select(Recording)
        .where(Recording.meeting_id == meeting.id, Recording.kind == RecordingKind.original)
        .order_by(Recording.created_at.desc())
        .limit(1)
    )
    if recording is None:
        return None, None
    remaining = int((link.expires_at - utcnow()).total_seconds())
    ttl = max(60, min(SHARE_AUDIO_TTL_S, remaining))
    url, _ = sign_audio_link(meeting.id, recording.id, ttl)
    audio = SharedAudio(url=url, mime=recording.mime, expires_in=ttl)
    peaks_row = await session.scalar(
        select(Recording)
        .where(Recording.meeting_id == meeting.id, Recording.kind == RecordingKind.peaks)
        .order_by(Recording.created_at.desc())
        .limit(1)
    )
    peaks: dict[str, Any] | None = None
    if peaks_row is not None:
        try:
            raw = await run_in_threadpool(get_storage().get_bytes, peaks_row.storage_key)
            peaks = json.loads(raw)
        except Exception as exc:  # noqa: BLE001 (waveform is optional on the share page)
            log.warning("share.peaks_unavailable", meeting_id=meeting.id, error=str(exc))
    return audio, peaks
