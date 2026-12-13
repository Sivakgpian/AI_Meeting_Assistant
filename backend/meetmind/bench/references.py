"""Reference transcripts (word lists with speaker and times) and RTTM files."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class RefWord:
    text: str
    start: float
    end: float
    speaker: str
    truncated: bool = False  # partial word ("des-"); excluded from WER references


@dataclass(slots=True)
class Reference:
    uri: str
    duration_s: float
    words: list[RefWord]
    speakers: dict[str, dict[str, str]] = field(default_factory=dict)
    source: dict[str, Any] = field(default_factory=dict)

    def scored_words(self) -> list[RefWord]:
        """Words used for WER, term and timestamp scoring (complete words only)."""
        return [w for w in self.words if not w.truncated]

    def to_json(self) -> dict[str, Any]:
        return {
            "uri": self.uri,
            "duration_s": self.duration_s,
            "speakers": self.speakers,
            "source": self.source,
            "words": [
                [w.text, round(w.start, 3), round(w.end, 3), w.speaker, int(w.truncated)]
                for w in self.words
            ],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Reference:
        return cls(
            uri=str(data["uri"]),
            duration_s=float(data["duration_s"]),
            speakers=dict(data.get("speakers", {})),
            source=dict(data.get("source", {})),
            words=[
                RefWord(str(t), float(s), float(e), str(spk), bool(trunc))
                for t, s, e, spk, trunc in data["words"]
            ],
        )


def load_reference(path: Path) -> Reference:
    return Reference.from_json(json.loads(path.read_text(encoding="utf-8")))


def save_reference(ref: Reference, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ref.to_json(), ensure_ascii=False, indent=0) + "\n", "utf-8")


@dataclass(frozen=True, slots=True)
class SpeakerTurn:
    start: float
    end: float
    speaker: str

    @property
    def duration(self) -> float:
        return self.end - self.start


def parse_rttm(text: str) -> tuple[str | None, list[SpeakerTurn]]:
    """`SPEAKER <uri> <chan> <start> <dur> <NA> <NA> <speaker> <NA> <NA>` lines -> turns."""
    uri: str | None = None
    turns: list[SpeakerTurn] = []
    for n, line in enumerate(text.splitlines(), start=1):
        parts = line.split()
        if not parts or parts[0].startswith((";", "#")):
            continue
        if parts[0] != "SPEAKER" or len(parts) < 8:
            raise ValueError(f"RTTM line {n} is not a SPEAKER record: {line!r}")
        uri = uri or parts[1]
        start, dur = float(parts[3]), float(parts[4])
        if dur < 0:
            raise ValueError(f"RTTM line {n} has a negative duration")
        turns.append(SpeakerTurn(start, start + dur, parts[7]))
    turns.sort(key=lambda t: (t.start, t.end, t.speaker))
    return uri, turns


def render_rttm(uri: str, turns: list[SpeakerTurn]) -> str:
    lines = [
        f"SPEAKER {uri} 1 {t.start:.3f} {t.duration:.3f} <NA> <NA> {t.speaker} <NA> <NA>"
        for t in sorted(turns, key=lambda t: (t.start, t.end, t.speaker))
        if t.duration > 0
    ]
    return "\n".join(lines) + "\n"


def speech_turns(words: list[RefWord], *, merge_gap_s: float = 0.3) -> list[SpeakerTurn]:
    """Per-speaker speech regions: the union of that speaker's word intervals, with pauses
    shorter than `merge_gap_s` bridged. Overlap between speakers is kept (RTTM allows it)."""
    by_speaker: dict[str, list[tuple[float, float]]] = {}
    for w in words:
        if w.end > w.start:
            by_speaker.setdefault(w.speaker, []).append((w.start, w.end))
    turns: list[SpeakerTurn] = []
    for speaker, spans in by_speaker.items():
        spans.sort()
        cur_s, cur_e = spans[0]
        for s, e in spans[1:]:
            if s - cur_e <= merge_gap_s:
                cur_e = max(cur_e, e)
            else:
                turns.append(SpeakerTurn(cur_s, cur_e, speaker))
                cur_s, cur_e = s, e
        turns.append(SpeakerTurn(cur_s, cur_e, speaker))
    turns.sort(key=lambda t: (t.start, t.end, t.speaker))
    return turns


def as_dict(obj: Any) -> dict[str, Any]:
    return asdict(obj)
