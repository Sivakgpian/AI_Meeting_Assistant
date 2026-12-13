"""Word-to-speaker assignment and speaker turns (pure functions, no I/O).

Rules (see docs/ARCHITECTURE.md): a word goes to the exclusive speaker segment that overlaps it
most; words touching no segment take the nearest segment within `max_gap_s`, else `UNKNOWN`.
Isolated single-word flips between two agreeing neighbours are smoothed away. Turns are
contiguous same-speaker runs, split at long pauses or when they grow too long.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field

from meetmind.asr.types import Word
from meetmind.diarization.types import DiarSegment

UNKNOWN = "UNKNOWN"
SENTENCE_END = (".", "?", "!")


@dataclass(slots=True)
class AssignedWord:
    word: Word
    speaker: str
    overlap: bool = False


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


def assign_speakers(
    words: list[Word], exclusive: list[DiarSegment], *, max_gap_s: float = 2.0
) -> list[AssignedWord]:
    segs = sorted(exclusive, key=lambda s: (s.start, s.end))
    starts = [s.start for s in segs]
    out: list[AssignedWord] = []
    for w in words:
        best: str | None = None
        best_overlap = 0.0
        # Candidate segments: those starting before the word ends; scan back while they may overlap.
        i = bisect_left(starts, w.end)
        j = i - 1
        while j >= 0 and segs[j].end > w.start - max_gap_s:
            s = segs[j]
            ov = min(w.end, s.end) - max(w.start, s.start)
            if ov > best_overlap:
                best_overlap, best = ov, s.speaker
            j -= 1
        if best is None:
            # Nearest segment by gap (previous ending before the word, next starting after it).
            prev = segs[i - 1] if i - 1 >= 0 else None
            nxt = segs[i] if i < len(segs) else None
            candidates: list[tuple[float, str]] = []
            if prev is not None:
                candidates.append((max(0.0, w.start - prev.end), prev.speaker))
            if nxt is not None:
                candidates.append((max(0.0, nxt.start - w.end), nxt.speaker))
            candidates = [c for c in candidates if c[0] <= max_gap_s]
            best = min(candidates)[1] if candidates else UNKNOWN
        out.append(AssignedWord(w, best))
    return out


def smooth_assignments(assigned: list[AssignedWord]) -> list[AssignedWord]:
    """Flip isolated single-word speaker changes to match agreeing neighbours."""
    if len(assigned) < 3:
        return assigned
    for i in range(1, len(assigned) - 1):
        prev, cur, nxt = assigned[i - 1], assigned[i], assigned[i + 1]
        if cur.speaker != prev.speaker and prev.speaker == nxt.speaker and prev.speaker != UNKNOWN:
            cur.speaker = prev.speaker
    # UNKNOWN words inherit the previous known speaker when adjacent.
    for i in range(len(assigned)):
        if assigned[i].speaker == UNKNOWN:
            if i > 0 and assigned[i - 1].speaker != UNKNOWN:
                if assigned[i].word.start - assigned[i - 1].word.end <= 1.0:
                    assigned[i].speaker = assigned[i - 1].speaker
    return assigned


def mark_overlaps(assigned: list[AssignedWord], overlapping: list[DiarSegment]) -> None:
    """A word is an overlap when two or more speakers are active at its midpoint."""
    segs = sorted(overlapping, key=lambda s: s.start)
    starts = [s.start for s in segs]
    for a in assigned:
        mid = (a.word.start + a.word.end) / 2
        i = bisect_left(starts, mid)
        active: set[str] = set()
        j = i - 1
        while j >= 0 and segs[j].end > mid - 30.0:  # 30 s look-back bound
            if segs[j].start <= mid < segs[j].end:
                active.add(segs[j].speaker)
            j -= 1
        if i < len(segs) and segs[i].start <= mid < segs[i].end:
            active.add(segs[i].speaker)
        a.overlap = len(active) >= 2


def build_turns(
    assigned: list[AssignedWord],
    *,
    gap_s: float = 1.5,
    max_duration_s: float = 45.0,
    max_words: int = 90,
) -> list[Turn]:
    turns: list[Turn] = []
    cur: Turn | None = None
    for a in assigned:
        w = a.word
        if cur is None:
            cur = Turn(a.speaker, w.start, w.end, [w], w.channel, a.overlap)
            continue
        gap = w.start - cur.end
        too_long = (w.end - cur.start) > max_duration_s or len(cur.words) >= max_words
        sentence_break = too_long and cur.words[-1].text.endswith(SENTENCE_END)
        if (
            a.speaker != cur.speaker
            or w.channel != cur.channel
            or gap > gap_s
            or sentence_break
            or (too_long and len(cur.words) >= max_words)
        ):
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
