"""Group words into readable segments before diarization exists (Phase 1)."""

from __future__ import annotations

from dataclasses import dataclass, field

from meetmind.asr.types import Word

SENTENCE_END = (".", "?", "!")


@dataclass(slots=True)
class Segment:
    start: float
    end: float
    words: list[Word] = field(default_factory=list)
    channel: int | None = None

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words).strip()


def build_segments(
    words: list[Word],
    *,
    max_duration_s: float = 30.0,
    max_words: int = 60,
    gap_s: float = 1.0,
) -> list[Segment]:
    """Split on sentence punctuation, long pauses, or size limits. Channel changes always split."""
    segments: list[Segment] = []
    current: Segment | None = None
    for w in words:
        if current is None:
            current = Segment(w.start, w.end, [w], w.channel)
            continue
        gap = w.start - current.end
        too_long = (w.end - current.start) > max_duration_s or len(current.words) >= max_words
        sentence_break = current.words[-1].text.endswith(SENTENCE_END) and gap > 0.15
        if w.channel != current.channel or gap > gap_s or too_long or sentence_break:
            segments.append(current)
            current = Segment(w.start, w.end, [w], w.channel)
        else:
            current.words.append(w)
            current.end = max(current.end, w.end)
    if current is not None:
        segments.append(current)
    return segments
