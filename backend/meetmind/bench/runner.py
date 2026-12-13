"""Run the production processing code on one dataset without the database and score it.

The stages call the same functions the worker uses: ffmpeg normalisation to 16 kHz mono,
Silero VAD with the vad stage's parameters, chunk planning + overlap reconciliation, the ASR
backend, segment building, the diarization backend, word-to-speaker alignment with the align
stage's parameters, and the glossary engine. Only persistence is left out.
"""

from __future__ import annotations

import os
import platform
import resource
import tempfile
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from meetmind.bench.datasets import REPO_ROOT, Dataset
from meetmind.bench.metrics import (
    TimedWord,
    diarization_errors,
    term_accuracy,
    timestamp_accuracy,
    wer_details,
)
from meetmind.bench.references import SpeakerTurn, load_reference, parse_rttm
from meetmind.core.logging import get_logger

log = get_logger(__name__)

Echo = Callable[[str], None]


def _rss_mb() -> float | None:
    """Current resident set size (Linux /proc), MB."""
    try:
        with open("/proc/self/status", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        return None
    return None


def _loadavg() -> float | None:
    try:
        return round(os.getloadavg()[0], 2)
    except OSError:
        return None


def _peak_rss_mb() -> float:
    """Peak RSS of this process so far (ru_maxrss is KiB on Linux)."""
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


@dataclass
class StageTiming:
    name: str
    seconds: float = 0.0
    rss_after_mb: float | None = None
    peak_rss_mb: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class BenchConfig:
    asr_backend: str
    asr_model: str
    quantization: str | None
    diarization: bool
    diar_backend: str
    max_chunk_s: int
    overlap_s: int
    batch_size: int
    glossary: bool = True

    def slug(self) -> str:
        model = self.asr_model.replace("nemo-", "").replace("parakeet-", "pk-")
        parts = [model, self.quantization or "fp32", "diar" if self.diarization else "asr"]
        return "-".join(p.replace("/", "_").replace(".", "") for p in parts)


def hardware_info(device: str) -> dict[str, Any]:
    info: dict[str, Any] = {
        "device": device,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
    }
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("model name"):
                    info["cpu"] = line.split(":", 1)[1].strip()
                    break
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    info["ram_total_mb"] = round(int(line.split()[1]) / 1024)
                    break
    except OSError:
        pass
    from importlib import metadata

    versions: dict[str, str | None] = {}
    for pkg in ("onnx-asr", "onnxruntime", "torch", "pyannote.audio", "jiwer", "pyannote.metrics"):
        try:
            versions[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            versions[pkg] = None
    info["packages"] = versions
    return info


class _Stages:
    def __init__(self, echo: Echo) -> None:
        self.timings: list[StageTiming] = []
        self._echo = echo

    @contextmanager
    def stage(self, name: str):  # type: ignore[no-untyped-def]
        timing = StageTiming(name)
        self._echo(f"  - {name} ...")
        t0 = time.perf_counter()
        try:
            yield timing
        finally:
            timing.seconds = round(time.perf_counter() - t0, 3)
            timing.rss_after_mb = _rss_mb()
            timing.peak_rss_mb = _peak_rss_mb()
            self.timings.append(timing)
            self._echo(f"    {name}: {timing.seconds:.2f} s, peak RSS {timing.peak_rss_mb} MB")


def transcript_scores(
    ref_words: list[TimedWord],
    hyp_words: list[TimedWord],
    corrected_words: list[TimedWord],
    corrections: list[Any],
    terms: tuple[str, ...],
    *,
    glossary: bool,
) -> dict[str, Any]:
    """WER/CER, timestamps and term accuracy, before and (optionally) after the glossary."""
    scores: dict[str, Any] = {
        "asr": wer_details(ref_words, hyp_words),
        "timestamps": timestamp_accuracy(ref_words, hyp_words),
        "terms_before_glossary": term_accuracy(ref_words, hyp_words, terms),
    }
    if glossary:
        scores["asr_after_glossary"] = wer_details(ref_words, corrected_words)
        scores["terms_after_glossary"] = term_accuracy(ref_words, corrected_words, terms)
        scores["glossary_corrections"] = [c.to_json() for c in corrections]
    return scores


def rescore_report(result: dict[str, Any], dataset: Dataset) -> dict[str, Any]:
    """Re-apply the current glossary engine and scoring to a report's stored hypothesis words
    (no audio processing). Diarization scores and timings are kept as measured."""
    from meetmind.glossary.engine import Term, Token, correct_tokens

    words = result["hypothesis"]["words"]
    hyp = [TimedWord(str(t), float(s), float(e)) for t, s, e in words]
    reference = load_reference(dataset.reference)
    ref_words = [TimedWord(w.text, w.start, w.end) for w in reference.scored_words()]
    tokens = [Token(w.text, w.start, w.end) for w in hyp]
    terms = tuple(result["config"].get("glossary_terms") or ())
    new_tokens, corrections = correct_tokens(tokens, [Term(t) for t in terms])
    corrected = [TimedWord(t.text, t.start, t.end) for t in new_tokens]
    scores = transcript_scores(
        ref_words, hyp, corrected, corrections, dataset.terms, glossary=bool(terms)
    )
    for key in ("diarization", "diarization_error"):
        if key in result["scores"]:
            scores[key] = result["scores"][key]
    out = {**result, "scores": scores}
    if "correct" in out["stages"]:
        out["stages"] = {
            **out["stages"],
            "correct": {**out["stages"]["correct"], "corrections": len(corrections)},
        }
    out["rescored_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    return out


def run_benchmark(dataset: Dataset, config: BenchConfig, *, echo: Echo = print) -> dict[str, Any]:
    from meetmind.alignment.assign import (
        assign_speakers,
        build_turns,
        mark_overlaps,
        smooth_assignments,
    )
    from meetmind.asr.backends import create_backend
    from meetmind.asr.segmenter import build_segments
    from meetmind.asr.types import AudioChunkData, Word
    from meetmind.audio import ffmpeg
    from meetmind.audio.chunking import offset_words, plan_chunks, reconcile_words
    from meetmind.audio.vad import _get_vad, detect_speech, load_mono_16k
    from meetmind.glossary.engine import Term, Token, correct_tokens
    from meetmind.pipeline.gpu import resolve_device, resolve_torch_device
    from meetmind.pipeline.stages.vad import VAD_PARAMS

    if not dataset.audio.is_file():
        raise FileNotFoundError(f"audio missing: {dataset.audio}")
    reference = load_reference(dataset.reference)
    stages = _Stages(echo)
    started = datetime.now(UTC)
    load_before = _loadavg()
    work = Path(tempfile.mkdtemp(prefix="meetmind-bench-"))
    try:
        with stages.stage("preprocess") as st:
            info = ffmpeg.probe(dataset.audio)
            wav = ffmpeg.to_mono_16k(dataset.audio, work / "normalized.wav")
            samples, sr = load_mono_16k(wav)
            duration = len(samples) / sr
            st.extra = {"duration_s": round(duration, 3), "source_sample_rate": info.sample_rate}

        with stages.stage("vad_load"):
            _get_vad()
        with stages.stage("vad") as st:
            regions = detect_speech(samples, sr, **VAD_PARAMS)
            st.extra = {
                "regions": len(regions),
                "speech_s": round(sum(e - s for s, e in regions), 2),
            }

        backend = create_backend(config.asr_backend, config.asr_model, config.quantization)
        device, device_reason = resolve_device(backend.capabilities.min_gpu_mb)
        with stages.stage("asr_load") as st:
            backend.load(device)
            st.extra = {"device": device, "device_reason": device_reason}
        try:
            with stages.stage("asr") as st:
                max_chunk = min(config.max_chunk_s, backend.capabilities.max_chunk_s)
                chunks = plan_chunks(
                    regions, duration_s=duration, max_chunk_s=max_chunk, overlap_s=config.overlap_s
                )
                batch = max(1, config.batch_size if device == "cuda" else min(config.batch_size, 2))
                per_chunk: list[list[Word]] = []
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
                    results = backend.transcribe_chunks(data, batch_size=len(data))
                    for c, res in zip(group, results, strict=True):
                        per_chunk.append(offset_words(res.words, c.start))
                words = reconcile_words(chunks, per_chunk) if chunks else []
                segments = build_segments(words)
                st.extra = {"chunks": len(chunks), "words": len(words), "segments": len(segments)}
        finally:
            backend.unload()

        diar_result = None
        diar_error: str | None = None
        if config.diarization:
            from meetmind.core.settings import get_settings
            from meetmind.diarization.backends import create_backend as create_diar
            from meetmind.pipeline.stages.diarize import diarization_configured

            ok, reason = diarization_configured(get_settings())
            if not ok:
                diar_error = reason
                echo(f"  ! diarization not configured: {reason}")
            else:
                diar = create_diar(config.diar_backend)
                ddev, dreason = resolve_torch_device(diar.min_gpu_mb)
                with stages.stage("diarize_load") as st:
                    diar.load(ddev)
                    st.extra = {"device": ddev, "device_reason": dreason}
                try:
                    with stages.stage("diarize") as st:
                        diar_result = diar.diarize(wav)
                        st.extra = {"speakers": diar_result.num_speakers}
                finally:
                    diar.unload()

        turns = None
        if diar_result is not None:
            with stages.stage("align") as st:
                assigned = smooth_assignments(
                    assign_speakers(words, diar_result.exclusive, max_gap_s=2.0)
                )
                mark_overlaps(assigned, diar_result.overlapping)
                turns = build_turns(assigned, gap_s=1.5, max_duration_s=45.0, max_words=90)
                st.extra = {
                    "turns": len(turns),
                    "overlap_words": sum(1 for a in assigned if a.overlap),
                    "unknown_words": sum(1 for a in assigned if a.speaker == "UNKNOWN"),
                }

        corrected_words = words
        corrections: list[Any] = []
        if config.glossary and dataset.terms:
            with stages.stage("correct") as st:
                tokens = [Token(w.text, w.start, w.end, 0, w.confidence, w.channel) for w in words]
                new_tokens, corrections = correct_tokens(tokens, [Term(t) for t in dataset.terms])
                corrected_words = [
                    Word(t.text, t.start, t.end, t.confidence, t.channel) for t in new_tokens
                ]
                st.extra = {"corrections": len(corrections)}

        echo("  - scoring ...")
        ref_words = [TimedWord(w.text, w.start, w.end) for w in reference.scored_words()]
        scores = transcript_scores(
            ref_words,
            [TimedWord(w.text, w.start, w.end) for w in words],
            [TimedWord(w.text, w.start, w.end) for w in corrected_words],
            corrections,
            dataset.terms,
            glossary=bool(config.glossary and dataset.terms),
        )
        if diar_result is not None and dataset.rttm is not None:
            _, ref_turns = parse_rttm(dataset.rttm.read_text(encoding="utf-8"))
            hyp_turns = [SpeakerTurn(s.start, s.end, s.speaker) for s in diar_result.overlapping]
            scores["diarization"] = diarization_errors(
                ref_turns, hyp_turns, duration_s=min(duration, reference.duration_s)
            )
        if diar_error:
            scores["diarization_error"] = diar_error

        processing = [t for t in stages.timings if not t.name.endswith("_load")]
        rtf = {t.name: round(t.seconds / duration, 4) for t in stages.timings}
        total_proc = sum(t.seconds for t in processing)
        return {
            "dataset": {
                "name": dataset.name,
                "description": dataset.description,
                "audio": dataset.audio.relative_to(REPO_ROOT).as_posix(),
                "duration_s": round(duration, 3),
                "reference_words": len(ref_words),
                "reference_speakers": len({w.speaker for w in reference.words}),
            },
            "config": {
                "asr_backend": config.asr_backend,
                "asr_model": config.asr_model,
                "quantization": config.quantization,
                "max_chunk_s": config.max_chunk_s,
                "overlap_s": config.overlap_s,
                "batch_size": config.batch_size,
                "vad": VAD_PARAMS,
                "diarization": config.diarization,
                "diar_backend": config.diar_backend if config.diarization else None,
                "glossary_terms": list(dataset.terms) if config.glossary else [],
            },
            "hardware": {
                **hardware_info(device),
                # Other processes compete for the CPU when the 1-minute load average exceeds the
                # thread count; speed numbers from such runs are upper bounds, not baselines.
                "loadavg_1m_start": load_before,
                "loadavg_1m_end": _loadavg(),
            },
            "started_at": started.isoformat(timespec="seconds"),
            "stages": {
                t.name: {
                    "seconds": t.seconds,
                    "rtf": rtf[t.name],
                    "rss_after_mb": t.rss_after_mb,
                    "peak_rss_mb": t.peak_rss_mb,
                    **t.extra,
                }
                for t in stages.timings
            },
            "rtf_total_processing": round(total_proc / duration, 4),
            "rtf_total_with_loads": round(sum(t.seconds for t in stages.timings) / duration, 4),
            "peak_rss_mb": _peak_rss_mb(),
            "scores": scores,
            "hypothesis": {
                "text": " ".join(w.text for w in words),
                "words": [[w.text, round(w.start, 3), round(w.end, 3)] for w in words],
                "turns": [
                    {
                        "speaker": t.speaker,
                        "start": round(t.start, 2),
                        "end": round(t.end, 2),
                        "text": t.text,
                    }
                    for t in (turns or [])
                ],
            },
        }
    finally:
        import shutil

        shutil.rmtree(work, ignore_errors=True)
