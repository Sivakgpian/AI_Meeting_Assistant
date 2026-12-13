"""Stage 4: speaker diarization on the normalized mono track. Skipped when every speaker has
their own channel (per_speaker channel map): channels are speakers, no clustering needed."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
from typing import Any

from meetmind.core.logging import get_logger
from meetmind.core.settings import Settings
from meetmind.db.models import Recording, RecordingKind
from meetmind.diarization.backends import create_backend
from meetmind.diarization.backends.pyannote_community1 import DiarizationSetupError
from meetmind.pipeline.context import StageContext
from meetmind.pipeline.gpu import resolve_torch_device
from meetmind.pipeline.stage import StageSkipped

log = get_logger(__name__)

ProgressItem = tuple[float, str | None]


def is_per_speaker(normalized: Recording | None) -> bool:
    return bool(normalized and (normalized.channel_map or {}).get("mode") == "per_speaker")


def diarization_configured(settings: Settings) -> tuple[bool, str]:
    """Whether the configured diarization backend can run at all (credentials, packages)."""
    if settings.diar_backend == "pyannote_community1":
        if not settings.hf_token:
            return False, (
                "HF_TOKEN is not set: create a Hugging Face token, accept the terms at "
                "https://huggingface.co/pyannote/speaker-diarization-community-1 and add it to .env"
            )
        # find_spec instead of importing: importing pyannote.audio pulls in torch (seconds).
        if importlib.util.find_spec("pyannote.audio") is None:
            return False, "pyannote.audio is not installed (uv sync --extra cpu or --extra gpu)"
        return True, "pyannote community-1"
    return True, settings.diar_backend


class DiarizeStage:
    name = "diarize"
    weight = 2.5

    def config(self, ctx: StageContext) -> dict[str, Any]:
        meta = ctx.meeting.meta or {}
        return {
            "backend": ctx.settings.diar_backend,
            "num_speakers": meta.get("num_speakers"),
            "min_speakers": meta.get("min_speakers"),
            "max_speakers": meta.get("max_speakers"),
            "version": 1,
        }

    async def outputs_present(self, ctx: StageContext) -> bool:
        normalized = await ctx.recording(RecordingKind.normalized)
        if is_per_speaker(normalized):
            return True
        diar = await ctx.recording(RecordingKind.diarization)
        return bool(diar and await ctx.exists(diar.storage_key))

    async def run(self, ctx: StageContext) -> dict[str, Any]:
        normalized = await ctx.recording(RecordingKind.normalized)
        if normalized is None:
            raise RuntimeError("Normalized audio missing; run preprocess first")
        if is_per_speaker(normalized):
            await ctx.progress(1.0, "Per-speaker channels: diarization not needed")
            return {"skipped": "per_speaker_channels"}
        configured, reason = diarization_configured(ctx.settings)
        if not configured:
            raise StageSkipped(reason)

        backend = create_backend(ctx.settings.diar_backend)
        device, reason = resolve_torch_device(backend.min_gpu_mb)
        await ctx.progress(0.0, f"Loading {backend.model_id} on {device}")
        try:
            await asyncio.to_thread(backend.load, device)
        except DiarizationSetupError as exc:
            # Gated model not accepted, bad token, download failure: the transcript already
            # exists, so degrade to unlabeled speakers instead of failing (and retrying) the job.
            await asyncio.to_thread(backend.unload)
            raise StageSkipped(str(exc)) from exc
        metrics: dict[str, Any] = {
            "backend": backend.name,
            "model": backend.model_id,
            "device": device,
            "device_reason": reason,
            "load_s": getattr(backend, "load_s", None),
        }
        try:
            path = await ctx.fetch(normalized)
            cfg = self.config(ctx)
            async with _ProgressRelay(ctx) as relay:
                result = await asyncio.to_thread(
                    backend.diarize,
                    path,
                    num_speakers=cfg["num_speakers"],
                    min_speakers=cfg["min_speakers"],
                    max_speakers=cfg["max_speakers"],
                    progress=relay.callback,
                )
        finally:
            await asyncio.to_thread(backend.unload)

        for old in await ctx.recordings(RecordingKind.diarization):
            await ctx.delete(old.storage_key)
            await ctx.session.delete(old)
        payload = json.dumps(result.to_json(), separators=(",", ":")).encode("utf-8")
        stored = await ctx.put_bytes(
            ctx.key("diarization.json"), payload, content_type="application/json"
        )
        ctx.session.add(
            Recording(
                meeting_id=ctx.meeting.id,
                kind=RecordingKind.diarization,
                storage_key=stored.key,
                mime="application/json",
                size_bytes=stored.size_bytes,
                duration_s=normalized.duration_s,
                checksum_sha256=stored.sha256,
            )
        )
        await ctx.session.flush()
        speech = sum(s.end - s.start for s in result.exclusive)
        metrics.update(
            {
                "num_speakers": result.num_speakers,
                "segments": len(result.overlapping),
                "speech_s": round(speech, 2),
                **{k: v for k, v in result.metrics.items() if k not in ("device", "model")},
            }
        )
        await ctx.progress(1.0, f"{result.num_speakers} speakers found")
        return metrics


class _ProgressRelay:
    """Forwards progress from the diarization thread to `ctx.progress` through a single
    consumer coroutine, so events publish sequentially and in order (one
    `run_coroutine_threadsafe` per event could commit out of order and its failures went
    unseen). Progress never goes backwards: a lower pct than the last published is dropped."""

    def __init__(self, ctx: StageContext) -> None:
        self._ctx = ctx
        self._loop = asyncio.get_running_loop()
        self._queue: asyncio.Queue[ProgressItem | None] = asyncio.Queue()
        self._consumer: asyncio.Task[None] | None = None
        self._last = -1.0

    def callback(self, pct: float, message: str | None) -> None:
        """Called from the diarization thread; hands the event to the loop without blocking."""
        with contextlib.suppress(RuntimeError):  # loop already closed (worker shutting down)
            self._loop.call_soon_threadsafe(self._queue.put_nowait, (pct, message))

    async def __aenter__(self) -> _ProgressRelay:
        self._consumer = asyncio.create_task(self._consume())
        return self

    async def __aexit__(self, *exc: object) -> None:
        # The thread has finished (to_thread returned or raised), and every callback it issued
        # was scheduled on the loop before its completion was, so they all precede this sentinel.
        self._queue.put_nowait(None)
        if self._consumer is not None:
            try:
                await self._consumer
            finally:
                self._consumer.cancel()

    async def _consume(self) -> None:
        while True:
            item = await self._queue.get()
            if item is None:
                return
            pct, message = item
            if pct < self._last:
                continue
            self._last = pct
            try:
                await self._ctx.progress(pct, message)
            except Exception as exc:  # noqa: BLE001
                log.warning("diarize.progress_failed", pct=round(pct, 3), error=str(exc))
