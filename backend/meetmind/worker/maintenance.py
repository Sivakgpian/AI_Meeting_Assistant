"""Background maintenance inside the worker process (Phase 7), independent of job processing:

* retention once a day (guarded by a Redis key so several workers run it once),
* calendar feed sync every `calendar_sync_interval_s`,
* calendar auto-join scheduling every 30 s (cheap: one indexed query).

Every task catches its own errors; a failing task never stops the worker or the others.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable

from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.session import get_session_factory

log = get_logger(__name__)

RETENTION_INTERVAL_S = 24 * 3600
AUTOJOIN_INTERVAL_S = 30
_RETENTION_GUARD = "mm:maintenance:retention"


async def run_retention_once_per_day() -> None:
    from meetmind.api.routers.enterprise_admin import remember_retention_run
    from meetmind.core.redis import get_redis
    from meetmind.retention.service import run_retention

    try:
        # NX + EX: the first worker to get here in a 24 h window runs it.
        acquired = await get_redis().set(
            _RETENTION_GUARD, "1", nx=True, ex=RETENTION_INTERVAL_S - 60
        )
    except Exception as exc:  # noqa: BLE001 (Redis down: run anyway, deletion is idempotent)
        log.warning("maintenance.retention_guard_unavailable", error=str(exc))
        acquired = True
    if not acquired:
        return
    now = utcnow()
    await run_retention(get_session_factory(), now=now)
    await remember_retention_run(now)


async def run_calendar_sync() -> None:
    from meetmind.calendar.service import sync_all

    result = await sync_all(get_session_factory())
    if result["connections"]:
        log.info("maintenance.calendar_synced", **result)


async def run_autojoin() -> None:
    from meetmind.calendar.service import schedule_due_events

    async with get_session_factory()() as session:
        handled = await schedule_due_events(session)
        await session.commit()
    if handled:
        log.info("maintenance.autojoin", events=handled)


async def _every(
    name: str, interval_s: float, task: Callable[[], Awaitable[None]], stop: asyncio.Event
) -> None:
    while not stop.is_set():
        started = time.monotonic()
        try:
            await task()
        except Exception as exc:  # noqa: BLE001
            log.error("maintenance.task_failed", task=name, error=str(exc))
        remaining = max(1.0, interval_s - (time.monotonic() - started))
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=remaining)


def start_maintenance(stop: asyncio.Event) -> list[asyncio.Task[None]]:
    settings = get_settings()
    if not settings.worker_maintenance:
        log.info("maintenance.disabled")
        return []
    # Retention is checked hourly; the Redis guard limits real runs to one per day.
    return [
        asyncio.create_task(_every("retention", 3600, run_retention_once_per_day, stop)),
        asyncio.create_task(
            _every("calendar_sync", settings.calendar_sync_interval_s, run_calendar_sync, stop)
        ),
        asyncio.create_task(_every("autojoin", AUTOJOIN_INTERVAL_S, run_autojoin, stop)),
    ]


async def stop_maintenance(tasks: list[asyncio.Task[None]]) -> None:
    for task in tasks:
        task.cancel()
    for task in tasks:
        with contextlib.suppress(asyncio.CancelledError):
            await task
