"""Executes a job stage by stage with reuse, metrics, progress, and failure handling."""

from __future__ import annotations

import traceback
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import Job, JobStage, JobStatus, Meeting, MeetingStatus, StageStatus
from meetmind.jobs import queue
from meetmind.pipeline.context import StageContext
from meetmind.pipeline.gpu import GpuMemorySampler, Timer, resolve_device
from meetmind.pipeline.progress import ProgressEvent, publish
from meetmind.pipeline.stage import StageSkipped, config_hash
from meetmind.pipeline.stages import STAGES, stage_index
from meetmind.storage.factory import get_storage

log = get_logger(__name__)


class JobCancelledError(Exception):
    pass


async def run_job(session: AsyncSession, job: Job) -> None:
    """Run every stage from job.start_stage. Commits after each stage so progress survives."""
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

    async def make_progress(stage_name: str, stage_weight: float):  # type: ignore[no-untyped-def]
        async def _progress(pct: float, message: str | None = None) -> None:
            overall = (done_weight + stage_weight * max(0.0, min(1.0, pct))) / total_weight * 100
            await publish(
                ProgressEvent(
                    type="progress",
                    job_id=job.id,
                    meeting_id=meeting.id,
                    status=JobStatus.running,
                    stage=stage_name,
                    stage_pct=round(pct * 100, 1),
                    overall_pct=round(overall, 1),
                    message=message,
                )
            )

        return _progress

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
            progress = await make_progress(stage.name, stage.weight)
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
            cfg = stage.config(ctx)
            row.config_hash = config_hash(cfg)
            if i < start and await stage.outputs_present(ctx):
                row.status = StageStatus.skipped
                row.metrics = {"reused": True}
                done_weight += stage.weight
                await session.commit()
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
                done_weight += stage.weight
                await session.commit()
                log.warning("stage.skipped", job_id=job.id, stage=stage.name, reason=skip.reason)
                await progress(1.0, f"{stage.name} skipped: {skip.reason}")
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
            if not await queue.heartbeat(session, job.id, job.leased_by or ""):
                raise RuntimeError("Lost job lease")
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
    except JobCancelledError:
        await session.rollback()
        await session.refresh(job)
        await session.refresh(meeting)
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
        try:
            import shutil

            shutil.rmtree(work_dir, ignore_errors=True)
        except OSError:
            pass
