"""Chunk planning for long recordings and timestamp reconciliation across chunk overlaps.

Rules (see docs/ARCHITECTURE.md D-005):
- Chunks are cut at VAD silence boundaries whenever possible, so no overlap is needed there.
- A speech region longer than `max_chunk_s` is split into windows with `overlap_s` overlap.
- Every chunk is padded by `pad_s` into surrounding silence so VAD cuts do not clip phonemes.
- After transcription, words inside an overlap zone are kept from whichever chunk puts them
  farther from its own boundary (midpoint rule), with a text+time de-duplication guard.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from meetmind.asr.types import Word

Region = tuple[float, float]


@dataclass(slots=True, frozen=True)
class Chunk:
    index: int
    start: float
    end: float
    # Overlap shared with the previous/next chunk because a long region was split.
    overlap_prev_s: float = 0.0
    overlap_next_s: float = 0.0

    @property
    def duration(self) -> float:
        return self.end - self.start


def merge_regions(regions: list[Region], min_gap_s: float = 0.3) -> list[Region]:
    """Merge VAD regions separated by gaps shorter than `min_gap_s`."""
    merged: list[Region] = []
    for start, end in sorted(regions):
        if merged and start - merged[-1][1] <= min_gap_s:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def plan_chunks(
    regions: list[Region],
    *,
    duration_s: float,
    max_chunk_s: float = 60.0,
    overlap_s: float = 5.0,
    pad_s: float = 0.25,
    split_gap_s: float = 2.0,
) -> list[Chunk]:
    """Pack speech regions into transcription chunks.

    - Consecutive regions are packed into one chunk while the chunk stays <= max_chunk_s and the
      silence gap between them is <= split_gap_s (long silences are cut, they carry no words).
    - A region longer than max_chunk_s is windowed with `overlap_s` overlap.
    """
    if max_chunk_s <= 0:
        raise ValueError("max_chunk_s must be positive")
    if overlap_s < 0 or overlap_s >= max_chunk_s:
        raise ValueError("overlap_s must be >= 0 and smaller than max_chunk_s")
    regions = [(max(0.0, s), min(duration_s, e)) for s, e in merge_regions(regions) if e > s]
    spans: list[tuple[float, float, float, float]] = []  # start, end, overlap_prev, overlap_next

    cur_start: float | None = None
    cur_end: float = 0.0

    def flush() -> None:
        nonlocal cur_start
        if cur_start is not None:
            spans.append((cur_start, cur_end, 0.0, 0.0))
            cur_start = None

    for start, end in regions:
        if end - start > max_chunk_s:
            flush()
            step = max_chunk_s - overlap_s
            win_start = start
            first = True
            while True:
                win_end = min(end, win_start + max_chunk_s)
                spans.append(
                    (
                        win_start,
                        win_end,
                        0.0 if first else overlap_s,
                        overlap_s if win_end < end else 0.0,
                    )
                )
                first = False
                if win_end >= end:
                    break
                win_start += step
            continue
        if cur_start is None:
            cur_start, cur_end = start, end
        elif end - cur_start <= max_chunk_s and start - cur_end <= split_gap_s:
            cur_end = end
        else:
            flush()
            cur_start, cur_end = start, end
    flush()

    chunks: list[Chunk] = []
    for i, (start, end, ov_prev, ov_next) in enumerate(spans):
        # Pad into silence without crossing into a neighbour's padded territory.
        prev_end = spans[i - 1][1] if i > 0 else 0.0
        next_start = spans[i + 1][0] if i + 1 < len(spans) else duration_s
        padded_start = (
            start if ov_prev else max(start - pad_s, (start + prev_end) / 2 if i > 0 else 0.0)
        )
        padded_end = (
            end
            if ov_next
            else min(end + pad_s, (end + next_start) / 2 if i + 1 < len(spans) else duration_s)
        )
        chunks.append(
            Chunk(i, max(0.0, padded_start), min(duration_s, padded_end), ov_prev, ov_next)
        )
    return chunks


_norm_re = re.compile(r"[^a-z0-9']+")


def _norm(text: str) -> str:
    return _norm_re.sub("", text.lower())


def reconcile_words(chunks: list[Chunk], per_chunk_words: list[list[Word]]) -> list[Word]:
    """Merge per-chunk word lists (absolute timestamps) into one monotonic list.

    For chunks that share an overlap zone, the zone midpoint decides ownership: words with a
    midpoint before it come from the earlier chunk, after it from the later chunk. Exact
    duplicates straddling the midpoint (same normalized text, start within 0.3 s) are dropped.
    """
    if len(chunks) != len(per_chunk_words):
        raise ValueError("chunks and per_chunk_words must align")
    merged: list[Word] = []
    for i, (chunk, words) in enumerate(zip(chunks, per_chunk_words, strict=True)):
        words = sorted(words, key=lambda w: (w.start, w.end))
        lower = -1.0
        upper = float("inf")
        if chunk.overlap_prev_s and i > 0:
            zone_start = chunk.start
            zone_end = chunks[i - 1].end
            lower = (zone_start + zone_end) / 2
        if chunk.overlap_next_s and i + 1 < len(chunks):
            zone_start = chunks[i + 1].start
            zone_end = chunk.end
            upper = (zone_start + zone_end) / 2
        for w in words:
            if not (lower <= w.mid < upper):
                continue
            if merged:
                last = merged[-1]
                if _norm(last.text) == _norm(w.text) and abs(last.start - w.start) < 0.3:
                    continue
                if w.start < last.end:
                    # Enforce monotonic timestamps (tiny overlaps from boundary rounding).
                    w = Word(w.text, last.end, max(w.end, last.end), w.confidence, w.channel)
            merged.append(w)
    return merged


def offset_words(words: list[Word], offset_s: float) -> list[Word]:
    return [
        Word(w.text, w.start + offset_s, w.end + offset_s, w.confidence, w.channel) for w in words
    ]
