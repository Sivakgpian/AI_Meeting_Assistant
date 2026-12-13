"""Stage 4: speaker diarization on the normalized mono track. Skipped when every speaker has
their own channel (per_speaker channel map): channels are speakers, no clustering needed."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from meetmind.core.settings import Settings
from meetmind.db.models import Recording, RecordingKind
from meetmind.diarization.backends import create_backend
from meetmind.pipeline.context import StageContext
from meetmind.pipeline.gpu import resolve_torch_device
from meetmind.pipeline.stage import StageSkipped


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
        try:
            import pyannote.audio  # noqa: F401
        except ImportError:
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
        return bool(diar and ctx.storage.exists(diar.storage_key))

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
        await asyncio.to_thread(backend.load, device)
        metrics: dict[str, Any] = {
            "backend": backend.name,
            "model": backend.model_id,
            "device": device,
            "device_reason": reason,
            "load_s": getattr(backend, "load_s", None),
        }
        try:
            path = await ctx.fetch(normalized)
            loop = asyncio.get_running_loop()

            def progress_cb(pct: float, message: str | None) -> None:
                asyncio.run_coroutine_threadsafe(ctx.progress(pct, message), loop)

            cfg = self.config(ctx)
            result = await asyncio.to_thread(
                backend.diarize,
                path,
                num_speakers=cfg["num_speakers"],
                min_speakers=cfg["min_speakers"],
                max_speakers=cfg["max_speakers"],
                progress=progress_cb,
            )
        finally:
            await asyncio.to_thread(backend.unload)

        for old in await ctx.recordings(RecordingKind.diarization):
            ctx.storage.delete(old.storage_key)
            await ctx.session.delete(old)
        payload = json.dumps(result.to_json(), separators=(",", ":")).encode("utf-8")
        stored = ctx.storage.put_bytes(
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
