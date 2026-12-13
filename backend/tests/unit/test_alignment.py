from __future__ import annotations

import pytest

from meetmind.alignment.assign import (
    UNKNOWN,
    AssignedWord,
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


def _bounds(turns: list) -> list[tuple[float, float]]:  # type: ignore[type-arg]
    return [(t.start, t.end) for t in turns]


# --- assign_speakers -------------------------------------------------------------------------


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
    assert assigned[0].overlap_frac == 1.0 and not assigned[0].via_gap
    assert assigned[1].overlap_frac == pytest.approx(0.6) and not assigned[1].via_gap
    assert assigned[2].via_gap and assigned[2].overlap_frac == 0.0
    assert not assigned[3].via_gap and assigned[3].overlap_frac == 0.0


def test_nearest_gap_tie_prefers_previous_segment() -> None:
    # Labels chosen so a (gap, label) tuple comparison would pick the next segment instead.
    exclusive = [DiarSegment(0.0, 5.0, "B"), DiarSegment(7.0, 10.0, "A")]
    assigned = assign_speakers([_w("hm", 5.5, 6.5)], exclusive)  # 0.5 s from both
    assert assigned[0].speaker == "B" and assigned[0].via_gap


def test_word_before_first_and_after_last_segment() -> None:
    exclusive = [DiarSegment(2.0, 5.0, "A"), DiarSegment(8.0, 10.0, "B")]
    words = [
        _w("early", 0.0, 0.5),  # 1.5 s before A -> A
        _w("late", 11.0, 11.5),  # 1.0 s after B -> B
        _w("later", 13.0, 13.5),  # 3.0 s after B -> UNKNOWN
    ]
    assigned = assign_speakers(words, exclusive)
    assert [a.speaker for a in assigned] == ["A", "B", UNKNOWN]
    assert [a.via_gap for a in assigned] == [True, True, False]
    far = assign_speakers([_w("early", 0.0, 0.5)], [DiarSegment(3.0, 5.0, "A")])
    assert far[0].speaker == UNKNOWN


def test_zero_length_word_at_boundary_is_assigned_by_containment() -> None:
    exclusive = [DiarSegment(0.0, 5.0, "A"), DiarSegment(5.0, 10.0, "B")]
    words = [_w("a", 2.0, 2.0), _w("b", 5.0, 5.0), _w("c", 10.0, 10.0)]
    assigned = assign_speakers(words, exclusive)
    assert [a.speaker for a in assigned] == ["A", "B", "B"]
    assert [a.via_gap for a in assigned] == [False, False, True]
    assert assigned[1].overlap_frac == 1.0


def test_assign_with_no_segments_is_unknown() -> None:
    assigned = assign_speakers([_w("a", 0, 1)], [])
    assert assigned[0].speaker == UNKNOWN


# --- smooth_assignments ----------------------------------------------------------------------


def test_smoothing_fixes_weak_isolated_flip_and_unknown() -> None:
    exclusive = [DiarSegment(0.0, 10.0, "A")]
    words = [_w(f"w{i}", i, i + 0.5) for i in range(5)]
    assigned = assign_speakers(words, exclusive)
    assigned[2].speaker, assigned[2].via_gap = "B", True  # weak isolated flip
    assigned[4].speaker = UNKNOWN
    smoothed = smooth_assignments(assigned)
    assert [a.speaker for a in smoothed] == ["A", "A", "A", "A", "A"]


def test_smoothing_keeps_confident_one_word_turn() -> None:
    exclusive = [
        DiarSegment(0.0, 10.0, "A"),
        DiarSegment(10.2, 11.0, "B"),
        DiarSegment(11.2, 20.0, "A"),
    ]
    words = [_w("right?", 9.0, 9.9), _w("Yes.", 10.3, 10.8), _w("So", 11.3, 11.6)]
    assigned = assign_speakers(words, exclusive)
    assert [a.speaker for a in assigned] == ["A", "B", "A"]
    assert assigned[1].overlap_frac == 1.0 and not assigned[1].via_gap
    assert [a.speaker for a in smooth_assignments(assigned)] == ["A", "B", "A"]


def test_smoothing_flips_weakly_overlapping_word() -> None:
    exclusive = [
        DiarSegment(0.0, 10.0, "A"),
        DiarSegment(10.0, 10.3, "B"),
        DiarSegment(10.3, 20.0, "A"),
    ]
    # 0.15 s in A, 0.3 s in B, 0.25 s in A again -> B with 0.3 / 0.7 of the word covered.
    words = [_w("a", 9.0, 9.5), _w("b", 9.85, 10.55), _w("c", 10.8, 11.2)]
    assigned = assign_speakers(words, exclusive)
    assert [a.speaker for a in assigned] == ["A", "B", "A"]
    assert assigned[1].overlap_frac < 0.5
    assert [a.speaker for a in smooth_assignments(assigned)] == ["A", "A", "A"]


def test_smoothing_ignores_distant_neighbours() -> None:
    far = [
        AssignedWord(_w("a", 0.2, 0.8), "A"),
        AssignedWord(_w("b", 30.2, 30.8), "B", via_gap=True),
        AssignedWord(_w("c", 60.2, 60.8), "A"),
    ]
    assert [a.speaker for a in smooth_assignments(far)] == ["A", "B", "A"]
    near = [
        AssignedWord(_w("a", 0.2, 0.8), "A"),
        AssignedWord(_w("b", 1.2, 1.8), "B", via_gap=True),
        AssignedWord(_w("c", 2.2, 2.8), "A"),
    ]
    assert [a.speaker for a in smooth_assignments(near)] == ["A", "A", "A"]


def test_two_word_unknown_inheritance() -> None:
    pair = [AssignedWord(_w("a", 0.0, 0.5), "A"), AssignedWord(_w("b", 0.6, 1.0), UNKNOWN)]
    assert [a.speaker for a in smooth_assignments(pair)] == ["A", "A"]
    apart = [AssignedWord(_w("a", 0.0, 0.5), "A"), AssignedWord(_w("b", 2.0, 2.5), UNKNOWN)]
    assert [a.speaker for a in smooth_assignments(apart)] == ["A", UNKNOWN]
    single = [AssignedWord(_w("a", 0.0, 0.5), UNKNOWN)]
    assert [a.speaker for a in smooth_assignments(single)] == [UNKNOWN]


# --- mark_overlaps ---------------------------------------------------------------------------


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


def test_overlap_sees_long_segment_behind_short_one() -> None:
    overlapping = [
        DiarSegment(0.0, 120.0, "A"),
        DiarSegment(10.0, 12.0, "B"),
        DiarSegment(100.0, 103.0, "B"),
    ]
    assigned = [
        AssignedWord(_w("x", 101.0, 101.4), "B"),  # A and B both speak (A started 100 s earlier)
        AssignedWord(_w("y", 50.0, 50.4), "A"),  # only A
        AssignedWord(_w("z", 11.0, 11.4), "B"),  # A and B
        AssignedWord(_w("q", 121.0, 121.4), UNKNOWN),  # nobody
    ]
    mark_overlaps(assigned, overlapping)
    assert [a.overlap for a in assigned] == [True, False, True, False]


# --- build_turns -----------------------------------------------------------------------------


def test_turns_split_on_gap_and_length() -> None:
    exclusive = [DiarSegment(0.0, 200.0, "A")]
    words = [_w(f"w{i}", i * 0.5, i * 0.5 + 0.4) for i in range(200)]
    words[100] = Word("w100", 60.0, 60.4)  # 10 s gap before it
    words[101:] = [
        Word(w.text, w.start + 10.0, w.end + 10.0) for w in words[101:]
    ]  # stay monotonic
    assigned = assign_speakers(words, exclusive)
    turns = build_turns(assigned, gap_s=1.5, max_duration_s=45.0, max_words=90)
    assert [len(t.words) for t in turns] == [90, 10, 90, 10]  # word cap, gap, word cap
    assert _bounds(turns) == [(0.0, 44.9), (45.0, 49.9), (60.0, 104.9), (105.0, 109.9)]


def test_turns_split_at_sentence_end_past_max_duration() -> None:
    words = [_w(f"w{i}", float(i), i + 0.6) for i in range(60)]
    for i in (20, 46, 50):
        words[i] = Word(f"w{i}.", words[i].start, words[i].end)
    turns = build_turns([AssignedWord(w, "A") for w in words], max_duration_s=45.0, max_words=90)
    # w20. is a sentence end but the turn is still short; the first sentence end after 45 s is w46.
    assert _bounds(turns) == [(0.0, 46.6), (47.0, 59.6)]
    assert turns[0].words[-1].text == "w46."


def test_turns_hard_ceiling_without_punctuation() -> None:
    words = [
        _w(f"w{i}", i * 1.8, i * 1.8 + 0.5) for i in range(80)
    ]  # 1.3 s pauses, no sentence ends
    turns = build_turns(
        [AssignedWord(w, "A") for w in words], gap_s=1.5, max_duration_s=45.0, max_words=90
    )
    assert all(t.end - t.start <= 90.0 for t in turns)
    assert [t.start for t in turns] == [0.0, words[50].start]
    assert sum(len(t.words) for t in turns) == 80
