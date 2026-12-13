from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from meetmind.api.request_info import client_ip
from meetmind.api.schemas.common import Message
from meetmind.api.schemas.meetings import JobOut, WorkerSystemOut
from meetmind.audit.service import record_audit
from meetmind.auth.deps import CurrentUser, OrgAdmin, SessionDep
from meetmind.core.errors import ConflictError, NotFoundError
from meetmind.core.settings import get_settings
from meetmind.db.models import Job, JobKind, JobStatus
from meetmind.intelligence.providers import create_provider
from meetmind.jobs import queue
from meetmind.meetings.access import get_meeting_for_edit, get_meeting_for_view
from meetmind.pipeline.gpu import gpu_info, resolve_device
from meetmind.pipeline.stages.diarize import diarization_configured
from meetmind.pipeline.stages.intelligence import intelligence_configured

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("", response_model=list[JobOut])
async def list_jobs(
    session: SessionDep,
    user: OrgAdmin,
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[JobOut]:
    stmt = select(Job).options(selectinload(Job.stages)).where(Job.org_id == user.org_id)
    if status:
        stmt = stmt.where(Job.status == status)
    rows = await session.scalars(stmt.order_by(Job.created_at.desc()).limit(limit))
    return [JobOut.model_validate(j) for j in rows.all()]


@router.get("/system", response_model=WorkerSystemOut)
async def system(session: SessionDep, user: OrgAdmin) -> WorkerSystemOut:
    settings = get_settings()
    info = gpu_info()
    device, reason = resolve_device()
    depth = await session.scalar(
        select(func.count()).select_from(Job).where(Job.status == JobStatus.queued)
    )
    running = await session.scalar(
        select(func.count()).select_from(Job).where(Job.status == JobStatus.running)
    )
    diar_ok, diar_reason = diarization_configured(settings)
    llm_ok, llm_reason = intelligence_configured(settings)
    if llm_ok:
        provider = create_provider(settings)
        try:
            llm_ok, llm_reason = await provider.check()
        finally:
            await provider.aclose()
    return WorkerSystemOut(
        gpu=asdict(info),
        device=device,
        device_reason=reason,
        asr_backend=settings.asr_backend,
        asr_model=settings.asr_model,
        diarization_backend=settings.diar_backend,
        diarization_configured=diar_ok,
        diarization_reason=diar_reason,
        llm_provider=settings.llm_provider,
        llm_model=settings.llm_model,
        llm_configured=llm_ok,
        llm_reason=llm_reason,
        queue_depth=int(depth or 0),
        running=int(running or 0),
    )


@router.get("/{job_id}", response_model=JobOut)
async def get_job(job_id: str, session: SessionDep, user: CurrentUser) -> JobOut:
    job = await session.scalar(
        select(Job).options(selectinload(Job.stages)).where(Job.id == job_id)
    )
    if job is None:
        raise NotFoundError("Job not found")
    await get_meeting_for_view(session, user, job.meeting_id)
    return JobOut.model_validate(job)


@router.post("/{job_id}/cancel", response_model=Message)
async def cancel_job(
    job_id: str, session: SessionDep, user: CurrentUser, request: Request
) -> Message:
    job = await session.get(Job, job_id)
    if job is None:
        raise NotFoundError("Job not found")
    meeting = await get_meeting_for_edit(session, user, job.meeting_id)
    if not await queue.cancel(session, job):
        raise ConflictError("Job is not queued or running")
    record_audit(
        session,
        action="job.cancelled",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"job_id": job.id},
    )
    return Message(message="Cancellation requested")


@router.post("/{job_id}/retry", response_model=JobOut)
async def retry_job(
    job_id: str, session: SessionDep, user: CurrentUser, request: Request
) -> JobOut:
    job = await session.scalar(
        select(Job).options(selectinload(Job.stages)).where(Job.id == job_id)
    )
    if job is None:
        raise NotFoundError("Job not found")
    meeting = await get_meeting_for_edit(session, user, job.meeting_id)
    if job.status not in (JobStatus.failed, JobStatus.cancelled):
        raise ConflictError("Only failed or cancelled jobs can be retried")
    new_job = await queue.enqueue(
        session,
        meeting=meeting,
        kind=JobKind(job.kind),
        start_stage=job.start_stage,
        created_by_user_id=user.id,
    )
    record_audit(
        session,
        action="job.retried",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"job_id": job.id, "new_job_id": new_job.id},
    )
    await session.refresh(new_job, attribute_names=["stages"])
    return JobOut.model_validate(new_job)
