"""Stage 3: speech recognition over VAD-bounded chunks, producing an immutable `asr_raw` version."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import numpy as np

from meetmind.asr.backends import create_backend
from meetmind.asr.segmenter import build_segments
from meetmind.asr.types import AudioChunkData, Word
from meetmind.audio.chunking import offset_words, plan_chunks, reconcile_words
from meetmind.audio.vad import load_mono_16k
from meetmind.core.logging import get_logger
from meetmind.db.models import Recording, RecordingKind, TranscriptVersion
from meetmind.meetings.transcripts import write_asr_version
from meetmind.pipeline.context import StageContext
from meetmind.pipeline.gpu import resolve_device

log = get_logger(__name__)


class ASRStage:
    name = "asr"
    weight = 4.0

    def config(self, ctx: StageContext) -> dict[str, Any]:
        s = ctx.settings
        return {
            "backend": s.asr_backend,
            "model": s.asr_model,
            "quantization": s.asr_quantization,
            "max_chunk_s": s.asr_max_chunk_s,
            "overlap_s": s.asr_overlap_s,
            "segmenter": {"max_duration_s": 30, "max_words": 60, "gap_s": 1.0},
        }

    async def outputs_present(self, ctx: StageContext) -> bool:
        from sqlalchemy import select

        current = await ctx.session.scalar(
            select(TranscriptVersion.id).where(
                TranscriptVersion.meeting_id == ctx.meeting.id,
                TranscriptVersion.is_current.is_(True),
            )
        )
        return current is not None

    async def run(self, ctx: StageContext) -> dict[str, Any]:
        s = ctx.settings
        backend = create_backend(s.asr_backend, s.asr_model, s.asr_quantization)
        device, reason = resolve_device(backend.capabilities.min_gpu_mb)
        await ctx.progress(0.0, f"Loading {s.asr_model} on {device}")
        await asyncio.to_thread(backend.load, device)
        metrics: dict[str, Any] = {
            "backend": backend.name,
            "model": backend.model_id,
            "device": device,
            "device_reason": reason,
            "load_s": getattr(backend, "load_s", None),
        }
        try:
            normalized = await ctx.recording(RecordingKind.normalized)
            if normalized is None or normalized.vad_regions is None:
                raise RuntimeError("VAD output missing; run vad first")
            per_speaker = (normalized.channel_map or {}).get("mode") == "per_speaker"
            sources: list[Recording] = (
                await ctx.recordings(RecordingKind.channel) if per_speaker else [normalized]
            )
            if not sources:
                sources = [normalized]

            all_words: list[Word] = []
            chunk_total = 0
            infer_total = 0.0
            t_stage = time.perf_counter()
            for src_n, rec in enumerate(sources):
                path = await ctx.fetch(rec)
                samples, sr = await asyncio.to_thread(load_mono_16k, path)
                duration = len(samples) / sr
                regions = [(float(a), float(b)) for a, b in (rec.vad_regions or [])]
                max_chunk = min(s.asr_max_chunk_s, backend.capabilities.max_chunk_s)
                chunks = plan_chunks(
                    regions, duration_s=duration, max_chunk_s=max_chunk, overlap_s=s.asr_overlap_s
                )
                chunk_total += len(chunks)
                per_chunk: list[list[Word]] = []
                batch = max(1, s.asr_batch_size if device == "cuda" else min(s.asr_batch_size, 2))
                for i in range(0, len(chunks), batch):
                    group = chunks[i : i + batch]
                    data = [
                        AudioChunkData(
                            samples=samples[int(c.start * sr) : int(c.end * sr)],
                            sample_rate=sr,
                            offset_s=c.start,
                        )
                        for c in group
                    ]
                    results = await asyncio.to_thread(
                        backend.transcribe_chunks, data, batch_size=len(data)
                    )
                    for c, res in zip(group, results, strict=True):
                        infer_total += res.metrics.get("infer_s", 0.0)
                        words = offset_words(res.words, c.start)
                        if per_speaker:
                            words = [
                                Word(w.text, w.start, w.end, w.confidence, rec.channel_index)
                                for w in words
                            ]
                        per_chunk.append(words)
                    done = (src_n + (i + len(group)) / max(len(chunks), 1)) / len(sources)
                    await ctx.progress(
                        0.05 + 0.9 * done, f"Transcribing chunk {i + len(group)}/{len(chunks)}"
                    )
                all_words.extend(reconcile_words(chunks, per_chunk) if chunks else [])
            if per_speaker:
                all_words.sort(key=lambda w: (w.start, w.end))
            await ctx.progress(0.96, "Building segments")
            segments = build_segments(all_words)
            wall = time.perf_counter() - t_stage
            metrics.update(
                {
                    "chunks": chunk_total,
                    "words": len(all_words),
                    "segments": len(segments),
                    "infer_s": round(infer_total, 2),
                    "transcribe_wall_s": round(wall, 2),
                    "rtfx_infer": round((ctx.meeting.duration_s or 0) / infer_total, 1)
                    if infer_total
                    else None,
                    "mean_confidence": _mean_conf(all_words),
                }
            )
            await write_asr_version(
                ctx.session,
                meeting=ctx.meeting,
                segments=segments,
                asr_backend=backend.name,
                asr_model=backend.model_id,
                config=self.config(ctx) | {"device": device},
                stats={k: v for k, v in metrics.items() if k not in ("device_reason",)},
            )
            await ctx.progress(1.0, f"{len(all_words)} words transcribed")
            return metrics
        finally:
            await asyncio.to_thread(backend.unload)


def _mean_conf(words: list[Word]) -> float | None:
    vals = [w.confidence for w in words if w.confidence is not None]
    return round(float(np.mean(vals)), 4) if vals else None
