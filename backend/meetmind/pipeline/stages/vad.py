"""Stage 2: speech regions (CPU) on the normalized mono track and on per-speaker channels."""

from __future__ import annotations

import asyncio
from typing import Any

from meetmind.audio.vad import detect_speech, load_mono_16k
from meetmind.db.models import RecordingKind
from meetmind.pipeline.context import StageContext

VAD_PARAMS = {"threshold": 0.5, "min_speech_s": 0.25, "min_silence_s": 0.4, "pad_s": 0.1}


class VADStage:
    name = "vad"
    weight = 0.5

    def config(self, ctx: StageContext) -> dict[str, Any]:
        return {"model": "silero-vad", **VAD_PARAMS}

    async def outputs_present(self, ctx: StageContext) -> bool:
        normalized = await ctx.recording(RecordingKind.normalized)
        return bool(normalized and normalized.vad_regions is not None)

    async def run(self, ctx: StageContext) -> dict[str, Any]:
        targets = []
        normalized = await ctx.recording(RecordingKind.normalized)
        if normalized is None:
            raise RuntimeError("Normalized audio missing; run preprocess first")
        targets.append(normalized)
        if (normalized.channel_map or {}).get("mode") == "per_speaker":
            targets.extend(await ctx.recordings(RecordingKind.channel))

        metrics: dict[str, Any] = {}
        total_speech = 0.0
        for n, rec in enumerate(targets):
            label = rec.kind if rec.channel_index is None else f"channel {rec.channel_index}"
            await ctx.progress(n / len(targets), f"Detecting speech ({label})")
            path = await ctx.fetch(rec)
            samples, sr = await asyncio.to_thread(load_mono_16k, path)
            regions = await asyncio.to_thread(detect_speech, samples, sr, **VAD_PARAMS)
            rec.vad_regions = [[s, e] for s, e in regions]
            speech = sum(e - s for s, e in regions)
            if rec.kind == RecordingKind.normalized:
                total_speech = speech
                metrics["regions"] = len(regions)
                metrics["speech_s"] = round(speech, 2)
                metrics["speech_ratio"] = (
                    round(speech / rec.duration_s, 3) if rec.duration_s else None
                )
        await ctx.session.flush()
        await ctx.progress(
            1.0, f"{metrics.get('regions', 0)} speech regions, {total_speech:.0f}s of speech"
        )
        return metrics
