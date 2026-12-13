"""Processing worker: leases one job at a time and runs the pipeline."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import socket

from meetmind.core.logging import configure_logging, get_logger
from meetmind.core.redis import close_redis
from meetmind.core.settings import get_settings
from meetmind.db.session import dispose_engine, get_session_factory
from meetmind.jobs import queue
from meetmind.pipeline.gpu import gpu_info
from meetmind.pipeline.runner import run_job

log = get_logger(__name__)


async def _heartbeat_loop(job_id: str, worker_id: str, interval_s: int) -> None:
    while True:
        await asyncio.sleep(interval_s)
        async with get_session_factory()() as session:
            ok = await queue.heartbeat(session, job_id, worker_id)
            await session.commit()
        if not ok:
            log.warning("heartbeat.lost_lease", job_id=job_id)
            return


async def worker_loop(stop: asyncio.Event, *, once: bool = False) -> int:
    settings = get_settings()
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    info = gpu_info()
    log.info(
        "worker.start",
        worker_id=worker_id,
        gpu=info.name,
        driver=info.driver,
        cuda_provider=info.cuda_provider,
        reason=info.reason,
    )
    processed = 0
    while not stop.is_set():
        async with get_session_factory()() as session:
            job = await queue.lease_next(session, worker_id)
            if job is None:
                await session.commit()
                if once:
                    break
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=settings.worker_poll_s)
                continue
            await session.commit()
            log.info("job.leased", job_id=job.id, meeting_id=job.meeting_id, attempt=job.attempt)
            hb = asyncio.create_task(_heartbeat_loop(job.id, worker_id, settings.job_heartbeat_s))
            try:
                await run_job(session, job, worker_id)
            finally:
                hb.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await hb
            processed += 1
            if once:
                break
    log.info("worker.stop", processed=processed)
    return processed


def main(once: bool = False) -> int:
    configure_logging()

    async def _run() -> int:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, stop.set)
        # Phase 7: retention + calendar loops run beside job processing (not in --once mode).
        from meetmind.worker.maintenance import start_maintenance, stop_maintenance

        maintenance = [] if once else start_maintenance(stop)
        # Phase 5: poll active Attendee bots every MM_CAPTURE_SYNC_INTERVAL_S (webhook fallback).
        from meetmind.capture.loop import start_capture_sync

        if not once:
            maintenance = [*maintenance, *start_capture_sync(stop)]
        try:
            return await worker_loop(stop, once=once)
        finally:
            await stop_maintenance(maintenance)
            await close_redis()
            await dispose_engine()

    return asyncio.run(_run())
