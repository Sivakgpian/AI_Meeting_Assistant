"""Upload a recording: streamed straight to object storage, then a processing job is queued."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import PurePosixPath
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Request, UploadFile

from meetmind.api.request_info import client_ip
from meetmind.api.routers.meetings import job_out, meeting_out
from meetmind.api.schemas.meetings import UploadResult
from meetmind.audit.service import record_audit
from meetmind.auth.deps import CurrentUser, SessionDep, get_team_role
from meetmind.core.errors import PermissionDeniedError, ValidationError
from meetmind.core.ids import new_id
from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import (
    Meeting,
    MeetingSource,
    MeetingStatus,
    Platform,
    Recording,
    RecordingKind,
    Team,
    Visibility,
)
from meetmind.jobs import queue
from meetmind.storage import get_storage
from meetmind.storage.factory import meeting_prefix

router = APIRouter(prefix="/uploads", tags=["uploads"])

ALLOWED_SUFFIXES = {
    ".wav",
    ".mp3",
    ".m4a",
    ".aac",
    ".flac",
    ".ogg",
    ".oga",
    ".opus",
    ".webm",
    ".mp4",
    ".mkv",
    ".mov",
    ".wma",
    ".aiff",
    ".amr",
    ".mka",
    ".m4v",
}
CHUNK = 4 * 1024 * 1024


async def _iter_upload(file: UploadFile, limit: int) -> AsyncIterator[bytes]:
    total = 0
    while True:
        chunk = await file.read(CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise ValidationError(f"File exceeds the upload limit of {limit // (1024 * 1024)} MB")
        yield chunk


@router.post("", response_model=UploadResult, status_code=201)
async def upload_recording(
    session: SessionDep,
    user: CurrentUser,
    request: Request,
    file: Annotated[UploadFile, File()],
    title: Annotated[str | None, Form()] = None,
    team_id: Annotated[str | None, Form()] = None,
    visibility: Annotated[Visibility, Form()] = Visibility.team,
    platform: Annotated[Platform, Form()] = Platform.upload,
    starts_at: Annotated[datetime | None, Form()] = None,
    per_speaker_channels: Annotated[bool, Form()] = False,
    # Phase 5 browser recorder: source "browser" plus the consent text the recorder confirmed.
    source: Annotated[Literal["upload", "browser"], Form()] = "upload",
    consent_notice: Annotated[str | None, Form(max_length=2000)] = None,
) -> UploadResult:
    settings = get_settings()
    filename = PurePosixPath(file.filename or "recording").name
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise ValidationError(f"Unsupported file type '{suffix or 'none'}'")
    consent_notice = consent_notice.strip() if consent_notice else None
    if source == "browser" and not consent_notice:
        raise ValidationError("Browser recordings must include the recording consent notice")
    if team_id:
        team = await session.get(Team, team_id)
        if team is None or team.org_id != user.org_id:
            raise ValidationError("Unknown team")
        if not user.is_org_admin and await get_team_role(session, user, team_id) is None:
            raise PermissionDeniedError("You are not a member of that team")
    elif visibility == Visibility.team:
        visibility = Visibility.private

    meeting = Meeting(
        id=new_id(),
        org_id=user.org_id,
        team_id=team_id,
        owner_user_id=user.id,
        title=(title or PurePosixPath(filename).stem)[:300],
        starts_at=starts_at or utcnow(),
        platform=platform,
        source=MeetingSource(source),
        visibility=visibility,
        status=MeetingStatus.uploaded,
        consent_notice=consent_notice,
    )
    session.add(meeting)
    await session.flush()

    key = f"{meeting_prefix(user.org_id, meeting.id)}/original{suffix}"
    stored = await get_storage().put_stream(
        key, _iter_upload(file, settings.max_upload_bytes), content_type=file.content_type
    )
    if stored.size_bytes == 0:
        raise ValidationError("Uploaded file is empty")
    recording = Recording(
        meeting_id=meeting.id,
        kind=RecordingKind.original,
        storage_key=stored.key,
        original_filename=filename,
        mime=file.content_type,
        size_bytes=stored.size_bytes,
        checksum_sha256=stored.sha256,
        channel_map={"mode": "per_speaker" if per_speaker_channels else "mixed"},
    )
    session.add(recording)
    job = await queue.enqueue(session, meeting=meeting, created_by_user_id=user.id)
    record_audit(
        session,
        action="meeting.uploaded",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={
            "filename": filename,
            "size_bytes": stored.size_bytes,
            "team_id": team_id,
            "source": source,
        },
    )
    await session.flush()
    return UploadResult(meeting=await meeting_out(session, meeting), job=job_out(job))
