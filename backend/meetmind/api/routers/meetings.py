from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool

from meetmind.api.request_info import client_ip
from meetmind.api.routers.speakers import speakers_out
from meetmind.api.schemas.common import Message
from meetmind.api.schemas.meetings import (
    AudioUrlOut,
    JobOut,
    JobStageOut,
    MeetingDetailOut,
    MeetingListOut,
    MeetingOut,
    MeetingUpdate,
    RecordingOut,
    ReprocessRequest,
    SegmentEdit,
    SegmentOut,
    TranscriptOut,
    TranscriptVersionOut,
    WordOut,
)
from meetmind.audit.service import record_audit
from meetmind.auth.deps import CurrentUser, SessionDep, get_team_role
from meetmind.core.errors import ConflictError, NotFoundError, ValidationError
from meetmind.core.settings import get_settings
from meetmind.db.models import (
    Job,
    JobKind,
    JobStatus,
    Meeting,
    Recording,
    RecordingKind,
    Team,
    TranscriptSegment,
    TranscriptVersion,
    TranscriptWord,
    User,
)
from meetmind.jobs import queue
from meetmind.meetings import speakers as speaker_service
from meetmind.meetings import transcripts
from meetmind.meetings.access import (
    get_meeting_for_edit,
    get_meeting_for_view,
    visible_meetings_query,
)
from meetmind.meetings.audio_links import sign_audio_link, verify_audio_link
from meetmind.pipeline.stages import STAGE_NAMES
from meetmind.storage import get_storage

router = APIRouter(prefix="/meetings", tags=["meetings"])


def job_out(job: Job) -> JobOut:
    """Serialize a job without triggering a lazy load of `stages` on an async session."""
    stages_loaded = "stages" in job.__dict__
    stages = [JobStageOut.model_validate(s) for s in job.stages] if stages_loaded else []
    fields = {name: getattr(job, name) for name in JobOut.model_fields if name != "stages"}
    return JobOut(**fields, stages=stages)


async def _latest_jobs(session: SessionDep, meeting_ids: list[str]) -> dict[str, Job]:
    if not meeting_ids:
        return {}
    rows = await session.scalars(
        select(Job)
        .options(selectinload(Job.stages))
        .where(Job.meeting_id.in_(meeting_ids))
        .order_by(Job.meeting_id, Job.created_at.desc())
    )
    latest: dict[str, Job] = {}
    for job in rows.all():
        latest.setdefault(job.meeting_id, job)
    return latest


async def ensure_no_active_job(session: SessionDep, meeting_id: str, message: str) -> None:
    """Refuse a mutation that would race the worker: a queued job may start any moment and a
    running one rewrites transcript versions and speakers in place."""
    active = await session.scalar(
        select(Job.id)
        .where(Job.meeting_id == meeting_id, Job.status.in_([JobStatus.queued, JobStatus.running]))
        .limit(1)
    )
    if active:
        raise ConflictError(message)


PROCESSING_MESSAGE = "Processing is running for this meeting; wait for it to finish"


async def meeting_out(session: SessionDep, meeting: Meeting) -> MeetingOut:
    return (await meetings_out(session, [meeting]))[0]


async def meetings_out(session: SessionDep, meetings: list[Meeting]) -> list[MeetingOut]:
    if not meetings:
        return []
    team_ids = {m.team_id for m in meetings if m.team_id}
    owner_ids = {m.owner_user_id for m in meetings if m.owner_user_id}
    teams = (
        {
            t.id: t.name
            for t in (await session.scalars(select(Team).where(Team.id.in_(team_ids)))).all()
        }
        if team_ids
        else {}
    )
    owners = (
        {
            u.id: u.name
            for u in (await session.scalars(select(User).where(User.id.in_(owner_ids)))).all()
        }
        if owner_ids
        else {}
    )
    jobs = await _latest_jobs(session, [m.id for m in meetings])
    return [
        MeetingOut.model_validate(m).model_copy(
            update={
                "team_name": teams.get(m.team_id or ""),
                "owner_name": owners.get(m.owner_user_id or ""),
                "latest_job": job_out(jobs[m.id]) if m.id in jobs else None,
            }
        )
        for m in meetings
    ]


def _encode_cursor(starts_at: datetime, meeting_id: str) -> str:
    raw = json.dumps([starts_at.isoformat(), meeting_id]).encode()
    return base64.urlsafe_b64encode(raw).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        starts, mid = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
        return datetime.fromisoformat(starts), str(mid)
    except Exception as exc:  # noqa: BLE001
        raise ValidationError("Invalid cursor") from exc


@router.get("", response_model=MeetingListOut)
async def list_meetings(
    session: SessionDep,
    user: CurrentUser,
    team_id: str | None = None,
    status: str | None = None,
    platform: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    cursor: str | None = None,
) -> MeetingListOut:
    base = visible_meetings_query(user)
    if team_id:
        base = base.where(Meeting.team_id == team_id)
    if status:
        base = base.where(Meeting.status == status)
    if platform:
        base = base.where(Meeting.platform == platform)
    if q:
        base = base.where(Meeting.title.ilike(f"%{q}%"))
    if from_:
        base = base.where(Meeting.starts_at >= from_)
    if to:
        base = base.where(Meeting.starts_at <= to)
    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    if cursor:
        c_start, c_id = _decode_cursor(cursor)
        base = base.where(
            (Meeting.starts_at < c_start) | ((Meeting.starts_at == c_start) & (Meeting.id < c_id))
        )
    rows = list(
        (
            await session.scalars(
                base.order_by(Meeting.starts_at.desc(), Meeting.id.desc()).limit(limit + 1)
            )
        ).all()
    )
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = _encode_cursor(rows[-1].starts_at, rows[-1].id)
    return MeetingListOut(
        items=await meetings_out(session, rows), next_cursor=next_cursor, total=int(total or 0)
    )


@router.get("/{meeting_id}", response_model=MeetingDetailOut)
async def get_meeting(meeting_id: str, session: SessionDep, user: CurrentUser) -> MeetingDetailOut:
    meeting = await get_meeting_for_view(session, user, meeting_id)
    base = await meeting_out(session, meeting)
    recordings = (
        await session.scalars(
            select(Recording)
            .where(Recording.meeting_id == meeting.id)
            .order_by(Recording.created_at)
        )
    ).all()
    current = await session.scalar(
        select(TranscriptVersion.id).where(
            TranscriptVersion.meeting_id == meeting.id, TranscriptVersion.is_current.is_(True)
        )
    )
    return MeetingDetailOut(
        **base.model_dump(),
        recordings=[RecordingOut.model_validate(r) for r in recordings],
        current_version_id=current,
        consent_notice=meeting.consent_notice,
    )


@router.patch("/{meeting_id}", response_model=MeetingOut)
async def update_meeting(
    meeting_id: str, body: MeetingUpdate, session: SessionDep, user: CurrentUser, request: Request
) -> MeetingOut:
    meeting = await get_meeting_for_edit(session, user, meeting_id)
    changes = body.model_dump(exclude_unset=True)
    if "team_id" in changes and changes["team_id"]:
        team = await session.get(Team, changes["team_id"])
        if team is None or team.org_id != user.org_id:
            raise ValidationError("Unknown team")
        if not user.is_org_admin and await get_team_role(session, user, team.id) is None:
            raise ValidationError("You are not a member of that team")
    for key, value in changes.items():
        setattr(meeting, key, value.value if hasattr(value, "value") else value)
    record_audit(
        session,
        action="meeting.updated",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={k: (v.value if hasattr(v, "value") else str(v)) for k, v in changes.items()},
    )
    return await meeting_out(session, meeting)


@router.delete("/{meeting_id}", response_model=Message)
async def delete_meeting(
    meeting_id: str, session: SessionDep, user: CurrentUser, request: Request
) -> Message:
    meeting = await get_meeting_for_edit(session, user, meeting_id)
    await ensure_no_active_job(
        session, meeting.id, "Cancel the queued or running job before deleting this meeting"
    )
    from meetmind.storage.factory import meeting_prefix

    deleted_objects = get_storage().delete_prefix(meeting_prefix(meeting.org_id, meeting.id))
    record_audit(
        session,
        action="meeting.deleted",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"title": meeting.title, "objects_deleted": deleted_objects},
    )
    await session.delete(meeting)
    return Message(message="Meeting and all its data were deleted")


@router.get("/{meeting_id}/audio", response_model=AudioUrlOut)
async def audio_url(
    meeting_id: str,
    session: SessionDep,
    user: CurrentUser,
    request: Request,
    kind: str = Query(default="original"),
    channel: int | None = None,
) -> AudioUrlOut:
    meeting = await get_meeting_for_view(session, user, meeting_id)
    if kind not in (RecordingKind.original, RecordingKind.normalized, RecordingKind.channel):
        raise ValidationError("kind must be original, normalized, or channel")
    stmt = select(Recording).where(Recording.meeting_id == meeting.id, Recording.kind == kind)
    if channel is not None:
        stmt = stmt.where(Recording.channel_index == channel)
    recording = await session.scalar(stmt.order_by(Recording.created_at.desc()).limit(1))
    if recording is None:
        raise NotFoundError("Recording not available")
    settings = get_settings()
    if settings.audio_delivery == "presigned":
        url = get_storage().presigned_get_url(
            recording.storage_key,
            expires_s=settings.s3_presign_ttl_s,
            filename=recording.original_filename,
        )
    else:
        url, _ = sign_audio_link(meeting.id, recording.id, settings.s3_presign_ttl_s)
    record_audit(
        session,
        action="meeting.audio_accessed",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"kind": kind},
    )
    return AudioUrlOut(
        url=url, expires_in=settings.s3_presign_ttl_s, mime=recording.mime, kind=kind
    )


@router.get("/{meeting_id}/audio/stream", include_in_schema=False)
async def audio_stream(
    meeting_id: str, rec: str, exp: int, sig: str, session: SessionDep, request: Request
) -> StreamingResponse:
    """Range-capable audio streaming behind a signed link (see meetings/audio_links.py)."""
    verify_audio_link(rec, exp, sig)
    recording = await session.get(Recording, rec)
    if recording is None or recording.meeting_id != meeting_id:
        raise NotFoundError("Recording not found")
    storage = get_storage()
    size: int = (
        recording.size_bytes
        if recording.size_bytes is not None
        else await run_in_threadpool(storage.size, recording.storage_key)
    )
    media_type = recording.mime or "application/octet-stream"
    start, end = 0, size - 1
    status = 200
    range_header = request.headers.get("range")
    if range_header and range_header.startswith("bytes="):
        spec = range_header[6:].split(",")[0].strip()
        first, _, last = spec.partition("-")
        if first:
            start = int(first)
            end = int(last) if last else size - 1
        elif last:  # suffix range: last N bytes
            start = max(0, size - int(last))
        if start >= size:
            return StreamingResponse(
                iter(()), status_code=416, headers={"Content-Range": f"bytes */{size}"}
            )
        end = min(end, size - 1)
        status = 206
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(end - start + 1),
        "Cache-Control": "private, max-age=600",
        "Content-Disposition": f'inline; filename="{recording.original_filename or "audio"}"',
    }
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    body = storage.iter_range(recording.storage_key, start, end)
    return StreamingResponse(
        iterate_in_threadpool(body), status_code=status, media_type=media_type, headers=headers
    )


@router.get("/{meeting_id}/peaks")
async def peaks(meeting_id: str, session: SessionDep, user: CurrentUser) -> Response:
    meeting = await get_meeting_for_view(session, user, meeting_id)
    recording = await session.scalar(
        select(Recording)
        .where(Recording.meeting_id == meeting.id, Recording.kind == RecordingKind.peaks)
        .order_by(Recording.created_at.desc())
        .limit(1)
    )
    if recording is None:
        raise NotFoundError("Waveform not available yet")
    data = get_storage().get_bytes(recording.storage_key)
    return Response(
        content=data,
        media_type="application/json",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get("/{meeting_id}/transcript", response_model=TranscriptOut)
async def get_transcript(
    meeting_id: str,
    session: SessionDep,
    user: CurrentUser,
    version: str | None = None,
    include_words: bool = True,
    speaker: Annotated[str | None, Query(description="Resolved speaker id to filter on")] = None,
) -> TranscriptOut:
    meeting = await get_meeting_for_view(session, user, meeting_id)
    stmt = select(TranscriptVersion).where(TranscriptVersion.meeting_id == meeting.id)
    stmt = (
        stmt.where(TranscriptVersion.id == version)
        if version
        else stmt.where(TranscriptVersion.is_current.is_(True))
    )
    ver = await session.scalar(stmt)
    if ver is None:
        raise NotFoundError("No transcript yet")
    resolved = await speaker_service.load_speakers(session, meeting.id)
    speakers = await speakers_out(session, meeting.id)
    segments = list(
        (
            await session.scalars(
                select(TranscriptSegment)
                .where(TranscriptSegment.version_id == ver.id)
                .order_by(TranscriptSegment.idx)
            )
        ).all()
    )

    def resolved_id(seg: TranscriptSegment) -> str | None:
        row = resolved.by_key.get(seg.speaker_key or "")
        return row.id if row else None

    def orphan_label(seg: TranscriptSegment) -> str | None:
        # A version aligned under an earlier diarization run can carry cluster keys whose
        # speaker rows were replaced since; expose the raw key so the UI is not left blank.
        if seg.speaker_key and seg.speaker_key not in resolved.by_key:
            return seg.speaker_key
        return None

    if speaker:
        segments = [s for s in segments if resolved_id(s) == speaker]
    words_by_segment: dict[str, list[WordOut]] = {}
    if include_words:
        rows = await session.execute(
            select(
                TranscriptWord.segment_id,
                TranscriptWord.idx,
                TranscriptWord.start_s,
                TranscriptWord.end_s,
                TranscriptWord.text,
                TranscriptWord.confidence,
                TranscriptWord.channel,
            )
            .where(TranscriptWord.version_id == ver.id)
            .order_by(TranscriptWord.idx)
        )
        for seg_id, idx, s, e, t, c, ch in rows.all():
            words_by_segment.setdefault(seg_id, []).append(
                WordOut(i=idx, s=s, e=e, t=t, c=c, ch=ch)
            )
    return TranscriptOut(
        version=TranscriptVersionOut.model_validate(ver),
        segments=[
            SegmentOut.model_validate(seg).model_copy(
                update={
                    "words": words_by_segment.get(seg.id, []),
                    "speaker_id": resolved_id(seg),
                    "speaker_label": orphan_label(seg),
                }
            )
            for seg in segments
        ],
        speakers=speakers,
    )


@router.get("/{meeting_id}/versions", response_model=list[TranscriptVersionOut])
async def list_versions(
    meeting_id: str, session: SessionDep, user: CurrentUser
) -> list[TranscriptVersionOut]:
    meeting = await get_meeting_for_view(session, user, meeting_id)
    rows = await session.scalars(
        select(TranscriptVersion)
        .where(TranscriptVersion.meeting_id == meeting.id)
        .order_by(TranscriptVersion.created_at.desc())
    )
    return [TranscriptVersionOut.model_validate(v) for v in rows.all()]


@router.post("/{meeting_id}/versions/{version_id}/restore", response_model=TranscriptVersionOut)
async def restore_version(
    meeting_id: str, version_id: str, session: SessionDep, user: CurrentUser, request: Request
) -> TranscriptVersionOut:
    meeting = await get_meeting_for_edit(session, user, meeting_id)
    await ensure_no_active_job(session, meeting.id, PROCESSING_MESSAGE)
    ver = await transcripts.set_current(session, meeting, version_id)
    record_audit(
        session,
        action="transcript.version_restored",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"version_id": version_id},
    )
    return TranscriptVersionOut.model_validate(ver)


@router.patch("/{meeting_id}/segments/{segment_id}", response_model=TranscriptOut)
async def edit_segment(
    meeting_id: str,
    segment_id: str,
    body: SegmentEdit,
    session: SessionDep,
    user: CurrentUser,
    request: Request,
) -> TranscriptOut:
    """Edit one segment's text as a new `user_edited` version; ASR output is never mutated."""
    meeting = await get_meeting_for_edit(session, user, meeting_id)
    await ensure_no_active_job(session, meeting.id, PROCESSING_MESSAGE)
    new_version = await transcripts.apply_user_edit(
        session, meeting, segment_id, body.text, user.id
    )
    record_audit(
        session,
        action="transcript.segment_edited",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"segment_id": segment_id, "version_id": new_version.id},
    )
    await session.flush()
    return await get_transcript(meeting_id, session, user, version=new_version.id)


@router.post("/{meeting_id}/reprocess", response_model=JobOut, status_code=202)
async def reprocess(
    meeting_id: str,
    body: ReprocessRequest,
    session: SessionDep,
    user: CurrentUser,
    request: Request,
) -> JobOut:
    meeting = await get_meeting_for_edit(session, user, meeting_id)
    if body.from_stage not in STAGE_NAMES:
        raise ValidationError(f"Unknown stage; choose one of {', '.join(STAGE_NAMES)}")
    await ensure_no_active_job(
        session, meeting.id, "A job is already queued or running for this meeting"
    )
    job = await queue.enqueue(
        session,
        meeting=meeting,
        kind=JobKind.reprocess,
        start_stage=body.from_stage,
        created_by_user_id=user.id,
    )
    record_audit(
        session,
        action="meeting.reprocess",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"from_stage": body.from_stage},
    )
    return job_out(job)
