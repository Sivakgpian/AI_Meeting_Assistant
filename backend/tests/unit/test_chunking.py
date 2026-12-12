from __future__ import annotations

import pytest

from meetmind.asr.types import Word
from meetmind.audio.chunking import (
    Chunk,
    merge_regions,
    offset_words,
    plan_chunks,
    reconcile_words,
)


def test_merge_regions_joins_small_gaps() -> None:
    regions = [(0.0, 1.0), (1.2, 2.0), (5.0, 6.0), (6.25, 7.0), (7.5, 8.0)]
    assert merge_regions(regions, min_gap_s=0.3) == [(0.0, 2.0), (5.0, 7.0), (7.5, 8.0)]


def test_plan_packs_regions_up_to_max() -> None:
    regions = [(0.0, 20.0), (21.0, 40.0), (41.0, 55.0), (56.0, 70.0)]
    chunks = plan_chunks(regions, duration_s=80.0, max_chunk_s=60.0, overlap_s=5.0, pad_s=0.25)
    assert [c.index for c in chunks] == [0, 1]
    assert chunks[0].start == 0.0
    assert chunks[0].end == pytest.approx(55.25)
    assert chunks[1].start == pytest.approx(55.75)
    assert chunks[1].end == pytest.approx(70.25)
    assert all(c.overlap_prev_s == 0 and c.overlap_next_s == 0 for c in chunks)
    assert all(c.duration <= 60.5 for c in chunks)


def test_plan_cuts_at_long_silence() -> None:
    regions = [(0.0, 10.0), (15.0, 20.0)]
    chunks = plan_chunks(regions, duration_s=30.0, max_chunk_s=60.0, split_gap_s=2.0)
    assert len(chunks) == 2
    assert chunks[0].end == pytest.approx(10.25)
    assert chunks[1].start == pytest.approx(14.75)


def test_plan_splits_long_region_with_overlap() -> None:
    chunks = plan_chunks([(0.0, 130.0)], duration_s=130.0, max_chunk_s=60.0, overlap_s=5.0)
    assert len(chunks) == 3
    assert (chunks[0].start, chunks[0].end) == (0.0, 60.0)
    assert (chunks[1].start, chunks[1].end) == (55.0, 115.0)
    assert (chunks[2].start, chunks[2].end) == (110.0, 130.0)
    assert chunks[0].overlap_next_s == 5.0 and chunks[1].overlap_prev_s == 5.0
    assert chunks[2].overlap_prev_s == 5.0 and chunks[2].overlap_next_s == 0.0


def test_plan_validates_arguments() -> None:
    with pytest.raises(ValueError):
        plan_chunks([(0.0, 1.0)], duration_s=1.0, max_chunk_s=10, overlap_s=10)
    with pytest.raises(ValueError):
        plan_chunks([(0.0, 1.0)], duration_s=1.0, max_chunk_s=0)


def test_plan_handles_empty_and_clamps() -> None:
    assert plan_chunks([], duration_s=10.0) == []
    chunks = plan_chunks([(-1.0, 12.0)], duration_s=10.0, max_chunk_s=60.0)
    assert chunks == [Chunk(0, 0.0, 10.0)]


def _w(text: str, start: float, end: float) -> Word:
    return Word(text, start, end)


def test_reconcile_overlap_midpoint_rule_and_dedupe() -> None:
    chunks = [Chunk(0, 0.0, 60.0, 0.0, 5.0), Chunk(1, 55.0, 100.0, 5.0, 0.0)]
    # Overlap zone 55-60, midpoint 57.5. Both chunks heard "quarterly" (~57.4) and "numbers" (~58).
    a = [
        _w("the", 54.0, 54.3),
        _w("quarterly", 57.2, 57.6),
        _w("numbers", 57.9, 58.3),
        _w("look", 59.0, 59.3),
    ]
    b = [
        _w("quarterly", 57.3, 57.7),
        _w("numbers", 57.95, 58.35),
        _w("look", 59.0, 59.3),
        _w("good", 60.1, 60.4),
    ]
    merged = reconcile_words(chunks, [a, b])
    assert [w.text for w in merged] == ["the", "quarterly", "numbers", "look", "good"]
    # "quarterly" (mid 57.4) came from chunk 0; "numbers" (mid 58.15) from chunk 1.
    assert merged[1].start == 57.2
    assert merged[2].start == 57.95
    starts = [w.start for w in merged]
    assert starts == sorted(starts)
    assert all(merged[i].end <= merged[i + 1].start + 1e-9 for i in range(len(merged) - 1))


def test_reconcile_without_overlap_concatenates() -> None:
    chunks = [Chunk(0, 0.0, 10.0), Chunk(1, 12.0, 20.0)]
    merged = reconcile_words(chunks, [[_w("a", 1, 2)], [_w("b", 13, 14)]])
    assert [w.text for w in merged] == ["a", "b"]
    with pytest.raises(ValueError):
        reconcile_words(chunks, [[]])


def test_offset_words() -> None:
    out = offset_words([_w("x", 0.5, 1.0)], 10.0)
    assert out[0].start == 10.5 and out[0].end == 11.0
