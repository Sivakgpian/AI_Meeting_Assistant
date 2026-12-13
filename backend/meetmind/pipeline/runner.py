"""Executes a job stage by stage with reuse, metrics, progress, and failure handling."""

from __future__ import annotations

import gc
import shutil
import sys
import traceback
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import Job, JobStage, JobStatus, Meeting, MeetingStatus, StageStatus
from meetmind.jobs import queue
from meetmind.pipeline.context import ProgressFn, StageContext
from meetmind.pipeline.gpu import GpuMemorySampler, Timer, resolve_device
from meetmind.pipeline.progress import ProgressEvent, publish
from meetmind.pipeline.stage import StageSkipped, config_hash
from meetmind.pipeline.stages import STAGES, stage_index
from meetmind.storage.factory import get_storage

log = get_logger(__name__)

# (id of the job whose run produced a stage's stored output, config hash of that run)
PriorOutput = tuple[str, str | None]


class JobCancelledError(Exception):
    pass


class LeaseLostError(Exception):
    """The job lease expired or another worker reclaimed it: its rows are no longer ours."""


def overall_progress(
    done_weight: float, stage_weight: float, pct: float, total_weight: float
) -> float:
    """Overall job percentage when the running stage is at `pct` (0..1), clamped to 0..100."""
    if total_weight <= 0:
        return 0.0
    overall = (done_weight + stage_weight * max(0.0, min(1.0, pct))) / total_weight * 100
    return max(0.0, min(100.0, overall))


def prior_outputs(
    rows: Iterable[tuple[str, str, str, str | None, dict[str, Any] | None]],
) -> dict[str, PriorOutput]:
    """Newest vouching row per stage, from `(stage, job_id, status, config_hash, metrics)` rows
    ordered newest first.

    A `done` row produced the stored output itself. A `skipped` row with `metrics.reused` vouches
    for the output of `metrics.reused_from_job`: the runner only reuses when the hashes matched,
    so its hash still describes that output. This keeps provenance across retries, whose stage
    rows replace the previous attempt's. Every other row is ignored.
    """
    out: dict[str, PriorOutput] = {}
    for stage, job_id, status, cfg_hash, metrics in rows:
        if stage in out:
            continue
        if status == StageStatus.done:
            out[stage] = (job_id, cfg_hash)
        elif status == StageStatus.skipped and (metrics or {}).get("reused"):
            out[stage] = (str((metrics or {}).get("reused_from_job") or job_id), cfg_hash)
    return out


def reuse_source(
    prior: PriorOutput | None, current_hash: str, *, own_job_id: str, explicit: bool
) -> str | None:
    """Id of the job whose stored output this run may reuse, or None to run the stage.

    Reuse requires the producing run's config hash to equal `current_hash`. `explicit` marks a
    stage at or after the job's start stage: an explicit reprocess from N always runs stages
    >= N on its first attempt, so there a retry may only pick up this job's own earlier attempt.
    """
    if prior is None or prior[1] != current_hash:
        return None
    if explicit and prior[0] != own_job_id:
        return None
    return prior[0]


async def _prior_outputs(session: AsyncSession, meeting_id: str) -> dict[str, PriorOutput]:
    """Latest stored-output provenance per stage across every job of the meeting."""
    result = await session.execute(
        select(
            JobStage.stage, JobStage.job_id, JobStage.status, JobStage.config_hash, JobStage.metrics
        )
        .join(Job, Job.id == JobStage.job_id)
        .where(
            Job.meeting_id == meeting_id,
            JobStage.status.in_([StageStatus.done, StageStatus.skipped]),
        )
        .order_by(JobStage.finished_at.desc().nulls_last(), JobStage.created_at.desc())
    )
    return prior_outputs(result.tuples().all())


def _release_memory() -> None:
    """Collect garbage a finished job left behind (tracebacks, model references) and hand CUDA
    cache back. Torch is only touched when something already imported it, so a CPU-only
    install (or one without torch at all) never pays for the import."""
    gc.collect()
    torch = sys.modules.get("torch")
    if torch is None:
        return
    try:
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception as exc:  # noqa: BLE001
        log.warning("gpu.empty_cache_failed", error=str(exc))


async def run_job(session: AsyncSession, job: Job, worker_id: str) -> None:
    """Run every stage from job.start_stage under `worker_id`'s lease. Commits after each stage
    so progress survives; once the lease is lost nothing more is written (another worker owns
    the job, its stage rows and the meeting now)."""
    settings = get_settings()
    meeting = await session.get(Meeting, job.meeting_id)
    if meeting is None:
        await queue.mark_failed(session, job, "Meeting no longer exists")
        job.status = JobStatus.failed
        await session.commit()
        return

    device, device_reason = resolve_device()
    work_dir = Path(settings.work_dir) / job.id
    work_dir.mkdir(parents=True, exist_ok=True)
    start = stage_index(job.start_stage)
    total_weight = sum(s.weight for s in STAGES)
    done_weight = 0.0
    meeting_id = meeting.id

    def make_progress(stage_name: str, stage_weight: float) -> ProgressFn:
        async def _progress(pct: float, message: str | None = None) -> None:
            await publish(
                ProgressEvent(
                    type="progress",
                    job_id=job.id,
                    meeting_id=meeting_id,
                    status=JobStatus.running,
                    stage=stage_name,
                    stage_pct=round(max(0.0, min(1.0, pct)) * 100, 1),
                    overall_pct=round(
                        overall_progress(done_weight, stage_weight, pct, total_weight), 1
                    ),
                    message=message,
                )
            )

        return _progress

    # Provenance of outputs earlier runs left behind, captured before this attempt's stage rows
    # replace the previous attempt's.
    prior = await _prior_outputs(session, meeting.id)

    # Fresh stage rows for this attempt.
    await session.execute(delete(JobStage).where(JobStage.job_id == job.id))
    await session.flush()
    stage_rows: dict[str, JobStage] = {}
    for stage in STAGES:
        row = JobStage(job_id=job.id, stage=stage.name, status=StageStatus.pending)
        session.add(row)
        stage_rows[stage.name] = row
    await session.flush()
    await session.commit()

    meeting.status = MeetingStatus.processing
    try:
        for i, stage in enumerate(STAGES):
            row = stage_rows[stage.name]
            progress = make_progress(stage.name, stage.weight)
            ctx = StageContext(
                job=job,
                meeting=meeting,
                settings=settings,
                storage=get_storage(),
                session=session,
                work_dir=work_dir,
                progress=progress,
                device=device,
                device_reason=device_reason,
            )
            row.config_hash = config_hash(stage.config(ctx))
            reused_from: str | None = None
            if (i < start or job.attempt > 1) and await stage.outputs_present(ctx):
                reused_from = reuse_source(
                    prior.get(stage.name),
                    row.config_hash,
                    own_job_id=job.id,
                    explicit=i >= start,
                )
            if reused_from is not None:
                row.status = StageStatus.skipped
                row.metrics = {"reused": True, "reused_from_job": reused_from}
                row.finished_at = utcnow()
                done_weight += stage.weight
                await session.commit()
                log.info("stage.reused", job_id=job.id, stage=stage.name, from_job=reused_from)
                continue
            if await queue.is_cancel_requested(session, job.id):
                raise JobCancelledError()
            row.status = StageStatus.running
            row.started_at = utcnow()
            await session.commit()
            await progress(0.0, f"Starting {stage.name}")
            log.info("stage.start", job_id=job.id, stage=stage.name, device=device)
            try:
                with GpuMemorySampler() as sampler, Timer() as timer:
                    metrics: dict[str, Any] = await stage.run(ctx)
            except StageSkipped as skip:
                await session.rollback()
                await session.refresh(job)
                await session.refresh(meeting)
                await session.refresh(row)
                row.status = StageStatus.skipped
                row.metrics = {"reason": skip.reason, **skip.metrics}
                row.finished_at = utcnow()
                await session.commit()
                log.warning("stage.skipped", job_id=job.id, stage=stage.name, reason=skip.reason)
                # Report this stage at 100 % before its weight moves into done_weight, or the
                # overall percentage overshoots and then drops back.
                await progress(1.0, f"{stage.name} skipped: {skip.reason}")
                done_weight += stage.weight
                continue
            metrics.update(sampler.metrics())
            metrics["wall_s"] = round(timer.elapsed, 3)
            metrics["device"] = device
            if meeting.duration_s:
                metrics["rtfx"] = (
                    round(meeting.duration_s / timer.elapsed, 2) if timer.elapsed else None
                )
            row.metrics = metrics
            row.status = StageStatus.done
            row.finished_at = utcnow()
            done_weight += stage.weight
            await session.commit()
            log.info("stage.done", job_id=job.id, stage=stage.name, wall_s=metrics["wall_s"])
            if not await queue.heartbeat(session, job.id, worker_id):
                raise LeaseLostError()
            await session.commit()
        await queue.mark_succeeded(session, job)
        await session.commit()
        await publish(
            ProgressEvent(
                type="status",
                job_id=job.id,
                meeting_id=meeting.id,
                status=JobStatus.succeeded,
                stage=None,
                stage_pct=100,
                overall_pct=100,
                message="Done",
            ),
            persist=False,
        )
    except LeaseLostError:
        # Whoever holds the lease now owns the job, its stage rows and the meeting.
        await session.rollback()
        log.warning("job.lease_lost", job_id=job.id, worker_id=worker_id)
    except JobCancelledError:
        await session.rollback()
        await session.refresh(job)
        await session.refresh(meeting)
        if not queue.owns_lease(job, worker_id):
            log.warning("job.lease_lost", job_id=job.id, worker_id=worker_id, during="cancel")
            return
        job.status = JobStatus.cancelled
        job.finished_at = utcnow()
        meeting.status = MeetingStatus.failed
        meeting.error = "Cancelled"
        await session.commit()
        await publish(
            ProgressEvent(
                type="status",
                job_id=job.id,
                meeting_id=meeting.id,
                status=JobStatus.cancelled,
                stage=job.current_stage,
                stage_pct=0,
                overall_pct=job.progress,
                message="Cancelled",
            ),
            persist=False,
        )
    except Exception as exc:  # noqa: BLE001
        await session.rollback()
        await session.refresh(job)
        await session.refresh(meeting)
        err = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
        log.error("job.failed", job_id=job.id, error=str(exc))
        if not queue.owns_lease(job, worker_id):
            log.warning("job.lease_lost", job_id=job.id, worker_id=worker_id, during="failure")
            return
        current = await session.scalar(
            select(JobStage).where(
                JobStage.job_id == job.id, JobStage.status == StageStatus.running
            )
        )
        if current:
            current.status = StageStatus.failed
            current.error = err[-4000:]
            current.finished_at = utcnow()
        await queue.mark_failed(session, job, err)
        if job.status == JobStatus.failed:
            meeting.status = MeetingStatus.failed
            meeting.error = str(exc)[:1000]
        await session.commit()
        await publish(
            ProgressEvent(
                type="status",
                job_id=job.id,
                meeting_id=meeting.id,
                status=job.status,
                stage=current.stage if current else None,
                stage_pct=0,
                overall_pct=job.progress,
                message=str(exc)[:300],
            ),
            persist=False,
        )
    finally:
        # Runs once the except block has released the exception and its traceback, so the
        # collector can actually free what a failed stage held (models, audio buffers).
        _release_memory()
        shutil.rmtree(work_dir, ignore_errors=True)
