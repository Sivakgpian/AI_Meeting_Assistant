"""Progress events: persisted on the job row and fanned out over Redis pub/sub for WebSockets."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy import update

from meetmind.core.logging import get_logger
from meetmind.core.redis import get_redis
from meetmind.db.models import Job
from meetmind.db.session import get_session_factory

log = get_logger(__name__)


def job_channel(job_id: str) -> str:
    return f"job:{job_id}"


def meeting_channel(meeting_id: str) -> str:
    return f"meeting:{meeting_id}"


@dataclass(slots=True)
class ProgressEvent:
    type: str  # progress | status
    job_id: str
    meeting_id: str
    status: str
    stage: str | None
    stage_pct: float
    overall_pct: float
    message: str | None = None
    extra: dict[str, Any] | None = None

    def to_json(self) -> str:
        return json.dumps(asdict(self), default=str)


async def publish(event: ProgressEvent, *, persist: bool = True) -> None:
    if persist:
        async with get_session_factory()() as session:
            await session.execute(
                update(Job)
                .where(Job.id == event.job_id)
                .values(progress=int(event.overall_pct), current_stage=event.stage)
            )
            await session.commit()
    try:
        redis = get_redis()
        payload = event.to_json()
        await redis.publish(job_channel(event.job_id), payload)
        await redis.publish(meeting_channel(event.meeting_id), payload)
    except Exception as exc:  # noqa: BLE001
        log.warning("progress.publish_failed", error=str(exc))
