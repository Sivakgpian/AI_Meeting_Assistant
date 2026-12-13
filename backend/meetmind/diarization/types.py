"""Diarization data types. Times are seconds, absolute within the recording."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass(slots=True)
class DiarSegment:
    start: float
    end: float
    speaker: str  # cluster label such as "SPEAKER_00"

    def to_json(self) -> list[Any]:
        return [round(self.start, 3), round(self.end, 3), self.speaker]


@dataclass(slots=True)
class DiarResult:
    """`exclusive` assigns every instant to at most one speaker (used for word assignment);
    `overlapping` keeps simultaneous speech (used to flag overlaps)."""

    exclusive: list[DiarSegment]
    overlapping: list[DiarSegment]
    num_speakers: int
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "version": 1,
            "num_speakers": self.num_speakers,
            "exclusive": [s.to_json() for s in self.exclusive],
            "overlapping": [s.to_json() for s in self.overlapping],
            "metrics": self.metrics,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DiarResult:
        return cls(
            exclusive=[DiarSegment(float(a), float(b), str(c)) for a, b, c in data["exclusive"]],
            overlapping=[
                DiarSegment(float(a), float(b), str(c)) for a, b, c in data["overlapping"]
            ],
            num_speakers=int(data["num_speakers"]),
            metrics=dict(data.get("metrics", {})),
        )


ProgressCallback = Callable[[float, str | None], None]


class DiarizationBackend(Protocol):
    name: str
    model_id: str
    min_gpu_mb: int

    def load(self, device: str) -> None: ...

    def unload(self) -> None: ...

    def diarize(
        self,
        wav_path: Path,
        *,
        min_speakers: int | None = None,
        max_speakers: int | None = None,
        num_speakers: int | None = None,
        progress: ProgressCallback | None = None,
    ) -> DiarResult: ...
