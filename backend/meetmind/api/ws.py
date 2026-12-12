"""WebSocket progress feed: clients subscribe to `job:{id}` or `meeting:{id}` channels."""

from __future__ import annotations

import asyncio
import contextlib
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from meetmind.auth.tokens import decode_access_token
from meetmind.core.errors import AuthenticationError
from meetmind.core.logging import get_logger
from meetmind.core.redis import get_redis
from meetmind.db.models import Job, Meeting, User
from meetmind.db.session import get_session_factory
from meetmind.meetings.access import can_view
from meetmind.pipeline.progress import ProgressEvent

log = get_logger(__name__)
router = APIRouter()


async def _authorize_channel(user: User, channel: str) -> str | None:
    """Return the meeting id behind a channel if the user may read it, else None."""
    kind, _, ident = channel.partition(":")
    async with get_session_factory()() as session:
        if kind == "meeting":
            meeting = await session.get(Meeting, ident)
            return ident if meeting and await can_view(session, user, meeting) else None
        if kind == "job":
            job = await session.get(Job, ident)
            if job is None:
                return None
            meeting = await session.get(Meeting, job.meeting_id)
            return job.meeting_id if meeting and await can_view(session, user, meeting) else None
    return None


async def _snapshot(channel: str) -> str | None:
    """Current state so a late subscriber does not wait for the next event."""
    kind, _, ident = channel.partition(":")
    async with get_session_factory()() as session:
        stmt = select(Job).options(selectinload(Job.stages))
        stmt = stmt.where(Job.id == ident) if kind == "job" else stmt.where(Job.meeting_id == ident)
        job = await session.scalar(stmt.order_by(Job.created_at.desc()).limit(1))
        if job is None:
            return None
        return ProgressEvent(
            type="snapshot",
            job_id=job.id,
            meeting_id=job.meeting_id,
            status=job.status,
            stage=job.current_stage,
            stage_pct=0,
            overall_pct=job.progress,
            message=job.error,
            extra={"stages": [{"stage": s.stage, "status": s.status} for s in job.stages]},
        ).to_json()


@router.websocket("/ws")
async def progress_ws(websocket: WebSocket) -> None:
    token = websocket.query_params.get("token")
    try:
        claims = decode_access_token(token or "")
    except AuthenticationError:
        await websocket.close(code=4401)
        return
    async with get_session_factory()() as session:
        user = await session.get(User, claims.user_id)
        if user is None or not user.is_active:
            await websocket.close(code=4401)
            return
    await websocket.accept()
    pubsub = get_redis().pubsub()
    subscribed: set[str] = set()

    async def pump() -> None:
        async for message in pubsub.listen():
            if message.get("type") == "message":
                await websocket.send_text(message["data"])

    pump_task: asyncio.Task[None] | None = None
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if "sub" in msg:
                channel = str(msg["sub"])
                if channel in subscribed or not await _authorize_channel(user, channel):
                    continue
                await pubsub.subscribe(channel)
                subscribed.add(channel)
                if pump_task is None:
                    pump_task = asyncio.create_task(pump())
                snap = await _snapshot(channel)
                if snap:
                    await websocket.send_text(snap)
            elif "unsub" in msg and msg["unsub"] in subscribed:
                await pubsub.unsubscribe(msg["unsub"])
                subscribed.discard(msg["unsub"])
            elif msg.get("ping"):
                await websocket.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001
        log.warning("ws.error", error=str(exc))
    finally:
        if pump_task:
            pump_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pump_task
        with contextlib.suppress(Exception):
            await pubsub.aclose()
