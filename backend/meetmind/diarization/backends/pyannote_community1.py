"""pyannote `speaker-diarization-community-1` (pyannote.audio 4.x). CC-BY-4.0 model, gated on
Hugging Face: HF_TOKEN must belong to an account that accepted the model's terms."""

from __future__ import annotations

import contextlib
import gc
import time
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from meetmind.core.errors import MeetMindError
from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.diarization.types import DiarResult, DiarSegment, ProgressCallback

log = get_logger(__name__)


class DiarizationSetupError(MeetMindError):
    code = "diarization_setup_error"


class PyannoteBackend:
    name = "pyannote_community1"
    DEFAULT_MODEL = "pyannote/speaker-diarization-community-1"
    min_gpu_mb = 1500

    def __init__(self, model_id: str = DEFAULT_MODEL) -> None:
        self.model_id = model_id
        self._pipeline: Any = None
        self.device = "cpu"
        self.load_s: float | None = None

    def load(self, device: str) -> None:
        token = get_settings().hf_token
        if not token:
            raise DiarizationSetupError(
                "HF_TOKEN is not set. Create a Hugging Face token, accept the terms at "
                f"https://huggingface.co/{self.model_id}, and put HF_TOKEN=... in .env"
            )
        import torch
        from pyannote.audio import Pipeline

        # A failed diarize() keeps its pipeline alive through the in-flight traceback while the
        # stage's `finally` calls unload(), so that unload frees nothing; by now the exception has
        # been released, so reclaim that memory before loading again.
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        t0 = time.perf_counter()
        try:
            pipeline = Pipeline.from_pretrained(self.model_id, token=token)
        except Exception as exc:  # noqa: BLE001
            raise DiarizationSetupError(
                f"Could not load {self.model_id}: {type(exc).__name__}: {str(exc)[:300]}. "
                "Check that the token is valid and the model terms were accepted."
            ) from exc
        if pipeline is None:
            raise DiarizationSetupError(
                f"{self.model_id} returned no pipeline; the model terms are probably not accepted"
            )
        if device == "cuda" and torch.cuda.is_available():
            pipeline.to(torch.device("cuda"))
            self.device = "cuda"
            # Keep activations small on 4-8 GB cards.
            for attr in ("segmentation_batch_size", "embedding_batch_size"):
                if hasattr(pipeline, attr):
                    setattr(pipeline, attr, 8)
        else:
            self.device = "cpu"
        self._pipeline = pipeline
        self.load_s = round(time.perf_counter() - t0, 2)
        log.info("diarization.loaded", model=self.model_id, device=self.device, load_s=self.load_s)

    def unload(self) -> None:
        self._pipeline = None
        gc.collect()
        with contextlib.suppress(Exception):
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()

    def diarize(
        self,
        wav_path: Path,
        *,
        min_speakers: int | None = None,
        max_speakers: int | None = None,
        num_speakers: int | None = None,
        progress: ProgressCallback | None = None,
    ) -> DiarResult:
        if self._pipeline is None:
            raise RuntimeError("Backend not loaded")
        import torch

        kwargs: dict[str, Any] = {}
        if num_speakers:
            kwargs["num_speakers"] = num_speakers
        else:
            if min_speakers:
                kwargs["min_speakers"] = min_speakers
            if max_speakers:
                kwargs["max_speakers"] = max_speakers
        if progress is not None:
            kwargs["hook"] = _ProgressHook(progress)

        audio: dict[str, Any] | None = _load_audio(wav_path)
        output: Any = None
        t0 = time.perf_counter()
        try:
            with torch.inference_mode():
                output = self._pipeline(audio, **kwargs)
            elapsed = time.perf_counter() - t0
            audio = None  # the waveform is not needed past this point
            return _to_result(output, elapsed=elapsed, device=self.device, model=self.model_id)
        except BaseException:
            # The exception's traceback keeps this frame alive while the stage's `finally` calls
            # unload(); drop the large locals now so the waveform and output can be freed.
            audio = output = None
            raise


def _load_audio(wav_path: Path) -> dict[str, Any]:
    """Read a WAV file as pyannote's in-memory input: a (1, samples) float32 mono tensor."""
    import torch

    data, sr = sf.read(str(wav_path), dtype="float32", always_2d=True)
    mono = data.mean(axis=1) if data.shape[1] > 1 else data[:, 0]
    waveform = torch.from_numpy(np.ascontiguousarray(mono)).unsqueeze(0)
    return {"waveform": waveform, "sample_rate": int(sr)}


def _to_result(output: Any, *, elapsed: float, device: str, model: str) -> DiarResult:
    overlapping_ann = getattr(output, "speaker_diarization", output)
    exclusive_ann = getattr(output, "exclusive_speaker_diarization", None)
    overlapping = _annotation_to_segments(overlapping_ann)
    exclusive = (
        _annotation_to_segments(exclusive_ann)
        if exclusive_ann is not None
        else _make_exclusive(overlapping)
    )
    speakers = {s.speaker for s in overlapping}
    return DiarResult(
        exclusive=exclusive,
        overlapping=overlapping,
        num_speakers=len(speakers),
        metrics={
            "infer_s": round(elapsed, 2),
            "device": device,
            "model": model,
            "exclusive_output": exclusive_ann is not None,
        },
    )


class _ProgressHook:
    """Adapts pyannote's hook(step_name, artifact, file=..., total=..., completed=...) calls.

    Step order in pyannote.audio 4.2 `SpeakerDiarization.apply()`: segmentation,
    speaker_counting, embeddings (one call per batch), discrete_diarization. The first update of
    every step is always forwarded; later updates of the same step only when they add at least
    `MIN_STEP` so the callback is not flooded. Progress never moves backwards.
    """

    STEPS: dict[str, tuple[float, float]] = {
        "segmentation": (0.02, 0.45),
        "speaker_counting": (0.45, 0.47),
        "embeddings": (0.47, 0.92),
        "discrete_diarization": (0.92, 0.98),
    }
    DEFAULT_RANGE = (0.92, 0.98)
    MIN_STEP = 0.02

    def __init__(self, progress: ProgressCallback) -> None:
        self._progress = progress
        self._last = 0.0
        self._step: str | None = None

    def __call__(
        self,
        step_name: str,
        step_artifact: Any = None,
        file: Any = None,
        total: int | None = None,
        completed: int | None = None,
    ) -> None:
        lo, hi = self.STEPS.get(step_name, self.DEFAULT_RANGE)
        frac = (completed / total) if total and completed is not None else 1.0
        pct = lo + (hi - lo) * max(0.0, min(1.0, frac))
        new_step = step_name != self._step
        self._step = step_name
        if not new_step and pct - self._last < self.MIN_STEP:
            return
        self._last = max(self._last, pct)
        self._progress(self._last, f"Diarization: {step_name.replace('_', ' ')}")


def _annotation_to_segments(annotation: Any) -> list[DiarSegment]:
    segments: list[DiarSegment] = []
    for turn, _, label in annotation.itertracks(yield_label=True):
        if turn.end > turn.start:
            segments.append(DiarSegment(float(turn.start), float(turn.end), str(label)))
    segments.sort(key=lambda s: (s.start, s.end))
    return segments


def _make_exclusive(overlapping: list[DiarSegment]) -> list[DiarSegment]:
    """Fallback when the pipeline offers no exclusive track: give every instant to at most one
    speaker. Two partially overlapping segments are split at the midpoint of the overlapped
    region; a segment nested inside a longer one keeps the second half of its span and the
    enclosing speaker resumes after it. The result is sorted, non-overlapping and made of fresh
    objects; the input is never mutated."""
    result: list[DiarSegment] = []
    for seg in sorted(overlapping, key=lambda s: (s.start, s.end)):
        if seg.end <= seg.start:
            continue
        piece = DiarSegment(seg.start, seg.end, seg.speaker)
        # Earlier pieces lying entirely after `piece` (tails of nested splits) cannot overlap it;
        # set them aside and restore them once `piece` is placed.
        after: list[DiarSegment] = []
        while result and result[-1].start >= piece.end:
            after.append(result.pop())
        if result and result[-1].end > piece.start:
            prev = result.pop()
            mid = (max(prev.start, piece.start) + min(prev.end, piece.end)) / 2
            result.append(DiarSegment(prev.start, mid, prev.speaker))
            if prev.end > piece.end:  # nested: the enclosing speaker resumes after `piece`
                after.append(DiarSegment(piece.end, prev.end, prev.speaker))
            piece = DiarSegment(mid, piece.end, piece.speaker)
        result.append(piece)
        result.extend(reversed(after))
    return result
