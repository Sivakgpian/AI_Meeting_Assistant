"""Shared state handed to every stage of a job.

Storage calls block (boto3 / local disk), so the context wraps them in `asyncio.to_thread`:
a multi-GB download must not stall the event loop, or the worker's heartbeat task cannot run
and the job lease expires mid-stage.
"""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.core.settings import Settings
from meetmind.db.models import Job, Meeting, Recording, RecordingKind
from meetmind.storage.base import Storage, StoredObject
from meetmind.storage.factory import meeting_prefix

ProgressFn = Callable[[float, str | None], Coroutine[Any, Any, None]]


@dataclass
class StageContext:
    job: Job
    meeting: Meeting
    settings: Settings
    storage: Storage
    session: AsyncSession
    work_dir: Path
    progress: ProgressFn
    device: str
    device_reason: str
    metrics: dict[str, Any] = field(default_factory=dict)

    @property
    def prefix(self) -> str:
        return meeting_prefix(self.meeting.org_id, self.meeting.id)

    def key(self, name: str) -> str:
        return f"{self.prefix}/{name}"

    def local(self, name: str) -> Path:
        return self.work_dir / name

    async def recording(
        self, kind: RecordingKind, channel_index: int | None = None
    ) -> Recording | None:
        stmt = select(Recording).where(
            Recording.meeting_id == self.meeting.id, Recording.kind == kind.value
        )
        if channel_index is not None:
            stmt = stmt.where(Recording.channel_index == channel_index)
        return await self.session.scalar(stmt.order_by(Recording.created_at.desc()).limit(1))

    async def recordings(self, kind: RecordingKind) -> list[Recording]:
        rows = await self.session.scalars(
            select(Recording)
            .where(Recording.meeting_id == self.meeting.id, Recording.kind == kind.value)
            .order_by(Recording.channel_index)
        )
        return list(rows.all())

    async def fetch(self, recording: Recording, name: str | None = None) -> Path:
        """Download a stored object into the work dir (cached per job) off the event loop."""
        target = self.local(name or Path(recording.storage_key).name)
        if not target.exists():
            await asyncio.to_thread(self.storage.download_to, recording.storage_key, target)
        return target

    # Blocking Storage calls, run in a worker thread so heartbeats and progress keep flowing.

    async def put_file(
        self, key: str, path: Path, *, content_type: str | None = None
    ) -> StoredObject:
        return await asyncio.to_thread(self.storage.put_file, key, path, content_type=content_type)

    async def put_bytes(
        self, key: str, data: bytes, *, content_type: str | None = None
    ) -> StoredObject:
        return await asyncio.to_thread(self.storage.put_bytes, key, data, content_type=content_type)

    async def get_bytes(self, key: str) -> bytes:
        return await asyncio.to_thread(self.storage.get_bytes, key)

    async def exists(self, key: str) -> bool:
        return await asyncio.to_thread(self.storage.exists, key)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self.storage.delete, key)

    def cleanup(self) -> None:
        shutil.rmtree(self.work_dir, ignore_errors=True)
