"""Voice activity detection with Silero VAD (ONNX, CPU). Returns speech regions in seconds."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

_vad: Any = None


def _get_vad() -> Any:
    global _vad  # noqa: PLW0603
    if _vad is None:
        import onnx_asr

        _vad = onnx_asr.load_vad("silero", providers=["CPUExecutionProvider"])
    return _vad


def load_mono_16k(path: Path) -> tuple[np.ndarray, int]:
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    mono = data.mean(axis=1) if data.shape[1] > 1 else data[:, 0]
    return np.ascontiguousarray(mono), int(sr)


def detect_speech(
    samples: np.ndarray,
    sample_rate: int = 16000,
    *,
    threshold: float = 0.5,
    min_speech_s: float = 0.25,
    min_silence_s: float = 0.4,
    pad_s: float = 0.1,
) -> list[tuple[float, float]]:
    vad = _get_vad()
    regions: list[tuple[float, float]] = []
    for start, end in vad.segment(
        samples,
        sample_rate=sample_rate,
        threshold=threshold,
        min_speech_duration_ms=int(min_speech_s * 1000),
        min_silence_duration_ms=int(min_silence_s * 1000),
        speech_pad_ms=int(pad_s * 1000),
    ):
        regions.append((round(float(start), 3), round(float(end), 3)))
    return regions
