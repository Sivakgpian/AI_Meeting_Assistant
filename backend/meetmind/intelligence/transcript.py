"""Transcript text for prompts: speaker-labelled lines with timestamps, token estimates,
chunking at turn boundaries, a char-offset -> time index, and the prompt-injection guard."""

from __future__ import annotations

import re
from dataclasses import dataclass

# A conservative chars-per-token for English with names and timestamps. Under-estimating the
# budget is safe (smaller chunks); over-estimating would overflow the context window.
CHARS_PER_TOKEN = 3.6


@dataclass(slots=True)
class Line:
    idx: int
    start_s: float
    end_s: float
    speaker: str
    text: str


def mmss(seconds: float) -> str:
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


_TIME = re.compile(r"^\s*(?:(\d{1,2}):)?(\d{1,3}):(\d{2})\s*$")


def parse_mmss(value: str | None) -> float | None:
    """'mm:ss' or 'h:mm:ss' -> seconds; None when the model wrote something else."""
    if not value:
        return None
    m = _TIME.match(value)
    if not m:
        return None
    h = int(m.group(1) or 0)
    return h * 3600 + int(m.group(2)) * 60 + int(m.group(3))


_TAG = re.compile(r"</?\s*transcript\s*>", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def guard_text(text: str) -> str:
    """Transcript content is untrusted: strip control characters and neutralise anything that
    looks like our own delimiter so spoken text cannot close the data block."""
    return _TAG.sub("[tag]", _CONTROL.sub("", text))


def format_line(line: Line) -> str:
    return f"[{mmss(line.start_s)}] {line.speaker}: {guard_text(line.text)}"


def estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 1


def render(lines: list[Line]) -> str:
    return "\n".join(format_line(line) for line in lines)


def chunk_lines(lines: list[Line], max_tokens: int) -> list[list[Line]]:
    """Greedy split at line boundaries so no chunk exceeds `max_tokens` (one oversized line
    still becomes its own chunk)."""
    chunks: list[list[Line]] = []
    current: list[Line] = []
    used = 0
    for line in lines:
        cost = estimate_tokens(format_line(line)) + 1
        if current and used + cost > max_tokens:
            chunks.append(current)
            current, used = [], 0
        current.append(line)
        used += cost
    if current:
        chunks.append(current)
    return chunks


@dataclass(slots=True)
class _Span:
    start: int
    end: int
    line: Line


class TranscriptIndex:
    """Plain spoken text of the whole transcript (no timestamps or names) with a map from
    character offsets back to the line they came from, for locating evidence quotes."""

    def __init__(self, lines: list[Line]) -> None:
        parts: list[str] = []
        self._spans: list[_Span] = []
        offset = 0
        for line in lines:
            text = guard_text(line.text).strip()
            if not text:
                continue
            self._spans.append(_Span(offset, offset + len(text), line))
            parts.append(text)
            offset += len(text) + 1  # the joining newline
        self.text = "\n".join(parts)
        self.lines = lines

    def __len__(self) -> int:
        return len(self.text)

    def locate(self, start: int, end: int) -> tuple[float, float]:
        """Time span covered by text[start:end], interpolated inside the touched lines."""
        first = self._span_at(start)
        last = self._span_at(max(start, end - 1))
        if first is None or last is None:
            return 0.0, 0.0
        return _interp(first, start), _interp(last, end)

    def _span_at(self, offset: int) -> _Span | None:
        lo, hi = 0, len(self._spans) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            span = self._spans[mid]
            if offset < span.start:
                hi = mid - 1
            elif offset > span.end:
                lo = mid + 1
            else:
                return span
        return self._spans[min(lo, len(self._spans) - 1)] if self._spans else None


def _interp(span: _Span, offset: int) -> float:
    length = max(1, span.end - span.start)
    frac = min(1.0, max(0.0, (offset - span.start) / length))
    return round(span.line.start_s + frac * (span.line.end_s - span.line.start_s), 2)
