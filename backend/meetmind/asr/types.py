"""Shared ASR data types. All times are seconds, absolute within the recording unless stated."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(slots=True)
class Word:
    text: str
    start: float
    end: float
    confidence: float | None = None
    channel: int | None = None

    @property
    def mid(self) -> float:
        return (self.start + self.end) / 2


@dataclass(slots=True)
class ASRSegment:
    """A sentence-ish unit as produced by the backend (before diarization/turns)."""

    text: str
    start: float
    end: float
    words: list[Word] = field(default_factory=list)


@dataclass(slots=True)
class ASRCapabilities:
    word_timestamps: bool
    phrase_boosting: bool
    streaming: bool
    max_chunk_s: int
    min_gpu_mb: int  # 0 = CPU only


@dataclass(slots=True)
class ASRChunkResult:
    """Transcription of one audio chunk; times are relative to the chunk start."""

    words: list[Word]
    text: str
    metrics: dict[str, float] = field(default_factory=dict)


class ASRBackend(Protocol):
    name: str
    model_id: str
    capabilities: ASRCapabilities

    def load(self, device: str) -> None: ...

    def unload(self) -> None: ...

    def transcribe_chunks(
        self,
        chunks: list[AudioChunkData],
        *,
        boost_phrases: list[str] | None = None,
        batch_size: int = 4,
    ) -> list[ASRChunkResult]: ...


@dataclass(slots=True)
class AudioChunkData:
    """PCM float32 mono 16 kHz samples for one chunk plus its absolute offset."""

    samples: object  # numpy.ndarray, typed loosely to keep numpy out of this module
    sample_rate: int
    offset_s: float
