"""Word-to-speaker assignment and speaker turns (pure functions, no I/O).

Rules (see docs/ARCHITECTURE.md): a word goes to the exclusive speaker segment that overlaps it
most; words touching no segment take the nearest segment within `max_gap_s`, else `UNKNOWN`.
A weakly assigned word (little overlap, or placed by the nearest-gap rule) between two close
neighbours that agree on another speaker is smoothed to that speaker. Turns are contiguous
same-speaker runs, split at long pauses or when they grow too long.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field

from meetmind.asr.types import Word
from meetmind.diarization.types import DiarSegment

UNKNOWN = "UNKNOWN"
SENTENCE_END = (".", "?", "!")
WEAK_OVERLAP_FRAC = 0.5  # below this share of the word's duration an assignment is weak
SMOOTH_NEIGHBOUR_GAP_S = 1.0  # neighbours further away than this never override a word
ZERO_LENGTH_OVERLAP_S = 1e-9  # a zero-length word inside a segment counts as this much overlap


@dataclass(slots=True)
class AssignedWord:
    """A word with its speaker. The defaults describe a confident assignment (for example
    per-channel audio); `assign_speakers` records how sure it was."""

    word: Word
    speaker: str
    overlap: bool = False  # two or more speakers active at the word midpoint (`mark_overlaps`)
    overlap_frac: float = 1.0  # share of the word covered by its segment; 1.0 = fully contained
    via_gap: bool = False  # placed by the nearest-gap fallback rather than by overlap


@dataclass(slots=True)
class Turn:
    speaker: str
    start: float
    end: float
    words: list[Word] = field(default_factory=list)
    channel: int | None = None
    has_overlap: bool = False

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words).strip()


def _prefix_max_end(segs: list[DiarSegment]) -> list[float]:
    """`out[j]` is the largest end among `segs[: j + 1]`. Segments sorted by start may nest, so a
    backward scan must stop on this running maximum, not on the current segment's own end."""
    out: list[float] = []
    running = float("-inf")
    for s in segs:
        running = max(running, s.end)
        out.append(running)
    return out


def _overlap_s(w: Word, s: DiarSegment) -> float:
    """Seconds of `w` covered by `s`. A zero-length word is its instant: inside `s` it counts as a
    tiny positive overlap so it is assigned by containment rather than by gap."""
    if w.end <= w.start:
        return ZERO_LENGTH_OVERLAP_S if s.start <= w.start < s.end else 0.0
    return min(w.end, s.end) - max(w.start, s.start)


def assign_speakers(
    words: list[Word], exclusive: list[DiarSegment], *, max_gap_s: float = 2.0
) -> list[AssignedWord]:
    segs = sorted(exclusive, key=lambda s: (s.start, s.end))
    starts = [s.start for s in segs]
    max_end = _prefix_max_end(segs)
    out: list[AssignedWord] = []
    for w in words:
        duration = w.end - w.start
        # Candidates are the segments starting before the word ends (at or before its instant for
        # a zero-length word), scanned backwards while an earlier one may still reach the word.
        i = bisect_left(starts, w.end) if duration > 0 else bisect_right(starts, w.start)
        best: DiarSegment | None = None
        best_overlap = 0.0
        prev: DiarSegment | None = None  # nearest candidate ending at or before the word
        j = i - 1
        while j >= 0 and max_end[j] >= w.start - max_gap_s:
            s = segs[j]
            ov = _overlap_s(w, s)
            if ov > best_overlap:
                best_overlap, best = ov, s
            elif ov <= 0.0 and (prev is None or s.end > prev.end):
                prev = s
            j -= 1
        if best is not None:
            frac = min(1.0, best_overlap / duration) if duration > 0 else 1.0
            out.append(AssignedWord(w, best.speaker, overlap_frac=frac))
            continue
        # Nothing overlaps: the nearest segment within max_gap_s, the previous one on a tie.
        nxt = segs[i] if i < len(segs) else None
        prev_gap = w.start - prev.end if prev is not None else float("inf")
        next_gap = nxt.start - w.end if nxt is not None else float("inf")
        if prev is not None and prev_gap <= next_gap and prev_gap <= max_gap_s:
            out.append(AssignedWord(w, prev.speaker, overlap_frac=0.0, via_gap=True))
        elif nxt is not None and next_gap <= max_gap_s:
            out.append(AssignedWord(w, nxt.speaker, overlap_frac=0.0, via_gap=True))
        else:
            out.append(AssignedWord(w, UNKNOWN, overlap_frac=0.0))
    return out


def smooth_assignments(assigned: list[AssignedWord]) -> list[AssignedWord]:
    """Smooth in place: a weakly assigned word between two close neighbours that agree on another
    speaker takes their speaker; UNKNOWN words inherit the previous known speaker when adjacent."""
    for i in range(1, len(assigned) - 1):  # needs three words; the range is empty otherwise
        prev, cur, nxt = assigned[i - 1], assigned[i], assigned[i + 1]
        if cur.speaker == prev.speaker or prev.speaker != nxt.speaker or prev.speaker == UNKNOWN:
            continue
        weak = cur.via_gap or cur.overlap_frac < WEAK_OVERLAP_FRAC
        close = (
            prev.word.end >= cur.word.start - SMOOTH_NEIGHBOUR_GAP_S
            and nxt.word.start <= cur.word.end + SMOOTH_NEIGHBOUR_GAP_S
        )
        if weak and close:
            cur.speaker = prev.speaker
    for i in range(1, len(assigned)):
        prev, cur = assigned[i - 1], assigned[i]
        if (
            cur.speaker == UNKNOWN
            and prev.speaker != UNKNOWN
            and cur.word.start - prev.word.end <= SMOOTH_NEIGHBOUR_GAP_S
        ):
            cur.speaker = prev.speaker
    return assigned


def mark_overlaps(assigned: list[AssignedWord], overlapping: list[DiarSegment]) -> None:
    """A word is an overlap when two or more speakers are active at its midpoint."""
    segs = sorted(overlapping, key=lambda s: (s.start, s.end))
    starts = [s.start for s in segs]
    max_end = _prefix_max_end(segs)
    for a in assigned:
        mid = a.word.mid
        active: set[str] = set()
        # Segments starting at or before the midpoint, scanned back while one may still cover it.
        j = bisect_right(starts, mid) - 1
        while j >= 0 and max_end[j] > mid:
            if segs[j].end > mid:
                active.add(segs[j].speaker)
            j -= 1
        a.overlap = len(active) >= 2


def build_turns(
    assigned: list[AssignedWord],
    *,
    gap_s: float = 1.5,
    max_duration_s: float = 45.0,
    max_words: int = 90,
) -> list[Turn]:
    """Group consecutive same-speaker, same-channel words into turns. A turn ends at a pause
    longer than `gap_s`, at `max_words`, at twice `max_duration_s`, or, once it is longer than
    `max_duration_s`, at the next sentence end."""
    turns: list[Turn] = []
    cur: Turn | None = None
    for a in assigned:
        w = a.word
        if cur is None:
            cur = Turn(a.speaker, w.start, w.end, [w], w.channel, a.overlap)
            continue
        duration = w.end - cur.start
        split = (
            a.speaker != cur.speaker
            or w.channel != cur.channel
            or w.start - cur.end > gap_s
            or len(cur.words) >= max_words
            or duration > 2 * max_duration_s
            or (duration > max_duration_s and cur.words[-1].text.endswith(SENTENCE_END))
        )
        if split:
            turns.append(cur)
            cur = Turn(a.speaker, w.start, w.end, [w], w.channel, a.overlap)
        else:
            cur.words.append(w)
            cur.end = max(cur.end, w.end)
            cur.has_overlap = cur.has_overlap or a.overlap
    if cur is not None:
        turns.append(cur)
    return turns


def speaker_stats(turns: list[Turn]) -> dict[str, dict[str, float]]:
    stats: dict[str, dict[str, float]] = {}
    for t in turns:
        s = stats.setdefault(
            t.speaker,
            {"talk_time_s": 0.0, "word_count": 0, "segment_count": 0, "first_start": t.start},
        )
        s["talk_time_s"] += max(0.0, t.end - t.start)
        s["word_count"] += len(t.words)
        s["segment_count"] += 1
        s["first_start"] = min(s["first_start"], t.start)
    return stats
