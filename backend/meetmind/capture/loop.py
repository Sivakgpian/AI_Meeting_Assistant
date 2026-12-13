"""Worker-side polling of active bots (webhook fallback for setups where Attendee cannot reach
the MeetMind API). Runs beside job processing as its own asyncio task, so a slow Attendee or a
recording download never blocks the pipeline; every error is caught and logged."""

from __future__ import annotations

import asyncio
import contextlib
import time

from meetmind.capture.attendee import configuration_problem
from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings

log = get_logger(__name__)


async def _capture_sync_forever(interval_s: float, stop: asyncio.Event) -> None:
    from meetmind.capture.service import sync_active_bots

    while not stop.is_set():
        started = time.monotonic()
        try:
            result = await sync_active_bots()
            if result.checked:
                log.info(
                    "capture.sync",
                    checked=result.checked,
                    fetched=result.fetched,
                    failed=result.failed,
                    errors=len(result.errors),
                )
        except Exception as exc:  # noqa: BLE001 - never stop the worker
            log.error("capture.sync_crashed", error=f"{type(exc).__name__}: {exc}")
        remaining = max(1.0, interval_s - (time.monotonic() - started))
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=remaining)


def start_capture_sync(stop: asyncio.Event) -> list[asyncio.Task[None]]:
    """One background task when Attendee is configured and polling is enabled."""
    settings = get_settings()
    problem = configuration_problem(settings)
    if problem or settings.capture_sync_interval_s <= 0:
        log.info("capture.sync_disabled", reason=problem or "MM_CAPTURE_SYNC_INTERVAL_S=0")
        return []
    return [
        asyncio.create_task(_capture_sync_forever(float(settings.capture_sync_interval_s), stop))
    ]
