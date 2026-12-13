"""Postgres-backed job queue (ARCHITECTURE D-002).

Leasing uses `SELECT ... FOR UPDATE SKIP LOCKED` so several workers can poll safely. A lease
expires if the worker stops heartbeating; expired leases are reclaimed by the next poll.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import Job, JobKind, JobStatus, Meeting, MeetingStatus

RETRY_BACKOFF_BASE_S = 30


async def enqueue(
    session: AsyncSession,
    *,
    meeting: Meeting,
    kind: JobKind = JobKind.process,
    start_stage: str = "preprocess",
    created_by_user_id: str | None = None,
    params: dict | None = None,
    priority: int = 100,
) -> Job:
    job = Job(
        org_id=meeting.org_id,
        meeting_id=meeting.id,
        kind=kind,
        start_stage=start_stage,
        status=JobStatus.queued,
        priority=priority,
        params=params or {},
        created_by_user_id=created_by_user_id,
    )
    session.add(job)
    meeting.status = MeetingStatus.processing
    meeting.error = None
    await session.flush()
    return job


async def lease_next(session: AsyncSession, worker_id: str) -> Job | None:
    """Atomically claim the next runnable job. Returns None when the queue is empty."""
    settings = get_settings()
    now = utcnow()
    stmt = (
        select(Job)
        .where(
            or_(
                and_(Job.status == JobStatus.queued, Job.run_after <= now),
                and_(Job.status == JobStatus.running, Job.lease_expires_at < now),  # stale
            )
        )
        .order_by(Job.priority, Job.run_after)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job = await session.scalar(stmt)
    if job is None:
        return None
    job.status = JobStatus.running
    job.leased_by = worker_id
    job.lease_expires_at = now + timedelta(seconds=settings.job_lease_s)
    job.attempt += 1
    job.started_at = job.started_at or now
    job.error = None
    await session.flush()
    return job


async def heartbeat(session: AsyncSession, job_id: str, worker_id: str) -> bool:
    settings = get_settings()
    res = await session.execute(
        update(Job)
        .where(Job.id == job_id, Job.leased_by == worker_id, Job.status == JobStatus.running)
        .values(lease_expires_at=utcnow() + timedelta(seconds=settings.job_lease_s))
    )
    return bool(getattr(res, "rowcount", 0))


def owns_lease(job: Job, worker_id: str, *, now: datetime | None = None) -> bool:
    """True while `worker_id` still holds an unexpired lease on `job` (as loaded from the DB).

    A worker must check this before writing a terminal state: once the lease expired, another
    worker may have reclaimed the job and its stage rows belong to that run.
    """
    if job.leased_by != worker_id or job.lease_expires_at is None:
        return False
    return job.lease_expires_at > (now if now is not None else utcnow())


async def mark_succeeded(session: AsyncSession, job: Job) -> None:
    job.status = JobStatus.succeeded
    job.finished_at = utcnow()
    job.progress = 100
    job.lease_expires_at = None
    job.leased_by = None


async def mark_failed(session: AsyncSession, job: Job, error: str) -> None:
    """Retry with exponential backoff until max_attempts, then fail permanently."""
    job.error = error[-4000:]
    job.lease_expires_at = None
    job.leased_by = None
    if job.attempt < job.max_attempts:
        job.status = JobStatus.queued
        job.run_after = utcnow() + timedelta(
            seconds=RETRY_BACKOFF_BASE_S * (2 ** (job.attempt - 1))
        )
    else:
        job.status = JobStatus.failed
        job.finished_at = utcnow()


async def cancel(session: AsyncSession, job: Job) -> bool:
    if job.status in (JobStatus.queued,):
        job.status = JobStatus.cancelled
        job.finished_at = utcnow()
        return True
    if job.status == JobStatus.running:
        # Cooperative: the worker checks this flag between stages.
        job.params = {**job.params, "cancel_requested": True}
        return True
    return False


async def is_cancel_requested(session: AsyncSession, job_id: str) -> bool:
    params = await session.scalar(select(Job.params).where(Job.id == job_id))
    return bool(params and params.get("cancel_requested"))
