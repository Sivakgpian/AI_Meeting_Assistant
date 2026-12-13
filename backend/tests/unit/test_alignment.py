from __future__ import annotations

from meetmind.alignment.assign import (
    UNKNOWN,
    assign_speakers,
    build_turns,
    mark_overlaps,
    smooth_assignments,
    speaker_stats,
)
from meetmind.asr.types import Word
from meetmind.diarization.types import DiarSegment


def _w(text: str, start: float, end: float) -> Word:
    return Word(text, start, end)


def test_assign_by_max_overlap_and_nearest() -> None:
    exclusive = [
        DiarSegment(0.0, 5.0, "A"),
        DiarSegment(5.0, 10.0, "B"),
        DiarSegment(20.0, 25.0, "A"),
    ]
    words = [
        _w("hi", 0.5, 0.9),  # inside A
        _w("there", 4.8, 5.3),  # straddles: 0.2 in A, 0.3 in B -> B
        _w("yes", 11.0, 11.4),  # gap 1.0 after B, 8.6 before A -> B (nearest within 2 s)
        _w("lost", 15.0, 15.5),  # 5 s from anything -> UNKNOWN
        _w("back", 21.0, 21.5),  # inside A
    ]
    assigned = assign_speakers(words, exclusive)
    assert [a.speaker for a in assigned] == ["A", "B", "B", UNKNOWN, "A"]


def test_smoothing_fixes_isolated_flip_and_unknown() -> None:
    exclusive = [DiarSegment(0.0, 10.0, "A")]
    words = [_w(f"w{i}", i, i + 0.5) for i in range(5)]
    assigned = assign_speakers(words, exclusive)
    assigned[2].speaker = "B"  # isolated flip
    assigned[4].speaker = UNKNOWN
    smoothed = smooth_assignments(assigned)
    assert [a.speaker for a in smoothed] == ["A", "A", "A", "A", "A"]


def test_overlap_flags_and_turns() -> None:
    exclusive = [DiarSegment(0.0, 4.0, "A"), DiarSegment(4.0, 8.0, "B")]
    overlapping = [DiarSegment(0.0, 5.0, "A"), DiarSegment(3.0, 8.0, "B")]
    words = [_w("one", 2.0, 2.5), _w("two", 3.2, 3.6), _w("three.", 4.2, 4.6), _w("four", 5.5, 5.9)]
    assigned = assign_speakers(words, exclusive)
    mark_overlaps(assigned, overlapping)
    assert [a.overlap for a in assigned] == [False, True, True, False]
    turns = build_turns(assigned)
    assert [(t.speaker, t.text) for t in turns] == [("A", "one two"), ("B", "three. four")]
    assert turns[0].has_overlap and turns[1].has_overlap
    stats = speaker_stats(turns)
    assert stats["A"]["word_count"] == 2 and stats["B"]["segment_count"] == 1
    assert abs(stats["A"]["talk_time_s"] - 1.6) < 1e-9


def test_turns_split_on_gap_and_length() -> None:
    exclusive = [DiarSegment(0.0, 200.0, "A")]
    words = [_w(f"w{i}", i * 0.5, i * 0.5 + 0.4) for i in range(200)]
    words[100] = Word("w100", 60.0, 60.4)  # 10 s gap before it
    assigned = assign_speakers(words, exclusive)
    turns = build_turns(assigned, gap_s=1.5, max_duration_s=45.0, max_words=90)
    assert all(len(t.words) <= 90 for t in turns)
    assert sum(len(t.words) for t in turns) == 200
    assert any(t.start == 60.0 for t in turns)


def test_assign_with_no_segments_is_unknown() -> None:
    assigned = assign_speakers([_w("a", 0, 1)], [])
    assert assigned[0].speaker == UNKNOWN
