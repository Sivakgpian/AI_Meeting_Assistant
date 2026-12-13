"""Stage 1: keep the original untouched, extract channels, derive mono 16 kHz, compute peaks."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from meetmind.audio import ffmpeg
from meetmind.audio.peaks import compute_peaks
from meetmind.db.base import utcnow
from meetmind.db.models import Recording, RecordingKind
from meetmind.pipeline.context import StageContext
from meetmind.pipeline.gpu import Timer

MAX_EXTRACTED_CHANNELS = 8


class PreprocessStage:
    name = "preprocess"
    weight = 1.0

    def config(self, ctx: StageContext) -> dict[str, Any]:
        return {"version": 1, "max_channels": MAX_EXTRACTED_CHANNELS}

    async def outputs_present(self, ctx: StageContext) -> bool:
        normalized = await ctx.recording(RecordingKind.normalized)
        peaks = await ctx.recording(RecordingKind.peaks)
        return bool(normalized and peaks and await ctx.exists(normalized.storage_key))

    async def run(self, ctx: StageContext) -> dict[str, Any]:
        original = await ctx.recording(RecordingKind.original)
        if original is None:
            raise RuntimeError("Meeting has no original recording")
        await ctx.progress(0.05, "Downloading recording")
        src = await ctx.fetch(original, "original" + _suffix(original))

        with Timer() as t_probe:
            info = await asyncio.to_thread(ffmpeg.probe, src)
        original.duration_s = info.duration_s
        original.sample_rate = info.sample_rate
        original.channels = info.channels
        ctx.meeting.duration_s = info.duration_s
        if ctx.meeting.ends_at is None and ctx.meeting.starts_at is not None:
            from datetime import timedelta

            ctx.meeting.ends_at = ctx.meeting.starts_at + timedelta(seconds=info.duration_s)
        await ctx.session.flush()

        # Remove derived artefacts from earlier runs (idempotent re-run).
        for kind in (RecordingKind.channel, RecordingKind.normalized, RecordingKind.peaks):
            for old in await ctx.recordings(kind):
                await ctx.delete(old.storage_key)
                await ctx.session.delete(old)
        await ctx.session.flush()

        metrics: dict[str, Any] = {
            "duration_s": info.duration_s,
            "source_sample_rate": info.sample_rate,
            "source_channels": info.channels,
            "source_codec": info.codec,
            "has_video": info.has_video,
            "probe_s": round(t_probe.elapsed, 3),
        }

        # "One speaker per channel" only means something for multi-channel files. A mono file
        # keeps the request on record but falls back to diarization.
        requested_mode = (original.channel_map or {}).get("mode", "mixed")
        derived_map = dict(original.channel_map or {})
        if requested_mode == "per_speaker" and info.channels <= 1:
            derived_map = {
                **derived_map,
                "mode": "mixed",
                "requested_mode": "per_speaker",
                "note": "single-channel file: per-speaker channels ignored, diarization used",
            }
            metrics["per_speaker_ignored"] = True

        # Per-channel extraction BEFORE any downmix (D-005).
        channel_count = min(info.channels, MAX_EXTRACTED_CHANNELS)
        if info.channels > 1:
            await ctx.progress(0.15, f"Extracting {channel_count} channels")
            with Timer() as t_ch:
                for i in range(channel_count):
                    dst = ctx.local(f"channel_{i}.wav")
                    await asyncio.to_thread(ffmpeg.extract_channel, src, dst, i)
                    stored = await ctx.put_file(
                        ctx.key(f"channel_{i}.wav"), dst, content_type="audio/wav"
                    )
                    ctx.session.add(
                        Recording(
                            meeting_id=ctx.meeting.id,
                            kind=RecordingKind.channel,
                            storage_key=stored.key,
                            mime="audio/wav",
                            size_bytes=stored.size_bytes,
                            duration_s=info.duration_s,
                            sample_rate=16000,
                            channels=1,
                            channel_index=i,
                            channel_map=derived_map,
                            checksum_sha256=stored.sha256,
                        )
                    )
            metrics["channels_extracted"] = channel_count
            metrics["channel_extract_s"] = round(t_ch.elapsed, 3)

        await ctx.progress(0.5, "Normalizing audio to 16 kHz mono")
        mono = ctx.local("normalized.wav")
        with Timer() as t_norm:
            await asyncio.to_thread(ffmpeg.to_mono_16k, src, mono)
        stored = await ctx.put_file(ctx.key("normalized.wav"), mono, content_type="audio/wav")
        ctx.session.add(
            Recording(
                meeting_id=ctx.meeting.id,
                kind=RecordingKind.normalized,
                storage_key=stored.key,
                mime="audio/wav",
                size_bytes=stored.size_bytes,
                duration_s=info.duration_s,
                sample_rate=16000,
                channels=1,
                channel_map=derived_map,
                checksum_sha256=stored.sha256,
            )
        )
        metrics["normalize_s"] = round(t_norm.elapsed, 3)

        await ctx.progress(0.8, "Computing waveform")
        with Timer() as t_peaks:
            peaks = await asyncio.to_thread(compute_peaks, mono)
        peaks_bytes = json.dumps(peaks, separators=(",", ":")).encode("utf-8")
        stored = await ctx.put_bytes(
            ctx.key("peaks.json"), peaks_bytes, content_type="application/json"
        )
        ctx.session.add(
            Recording(
                meeting_id=ctx.meeting.id,
                kind=RecordingKind.peaks,
                storage_key=stored.key,
                mime="application/json",
                size_bytes=stored.size_bytes,
                duration_s=info.duration_s,
                checksum_sha256=stored.sha256,
            )
        )
        metrics["peaks_s"] = round(t_peaks.elapsed, 3)
        metrics["peaks_points"] = peaks["length"]
        ctx.meeting.updated_at = utcnow()
        await ctx.session.flush()
        await ctx.progress(1.0, "Audio prepared")
        return metrics


def _suffix(recording: Recording) -> str:
    name = recording.original_filename or recording.storage_key
    dot = name.rfind(".")
    return name[dot:].lower() if dot != -1 and len(name) - dot <= 6 else ".bin"
