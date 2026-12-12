from __future__ import annotations

import math

from meetmind.asr.segmenter import build_segments
from meetmind.asr.types import Word
from meetmind.asr.words import tokens_to_words


def test_tokens_to_words_groups_subwords_and_confidence() -> None:
    tokens = [" He", " h", "op", "ed", " there", " would", " be", " ste", "w", "."]
    starts = [0.32, 0.48, 0.64, 0.8, 0.96, 1.12, 1.28, 1.44, 1.68, 1.9]
    ends = [0.44, 0.6, 0.76, 0.9, 1.08, 1.24, 1.4, 1.6, 1.8, 1.95]
    lps = [math.log(0.9)] * 10
    words = tokens_to_words(tokens, starts, ends, lps)
    assert [w.text for w in words] == ["He", "hoped", "there", "would", "be", "stew."]
    assert words[1].start == 0.48 and words[1].end == 0.9
    assert words[-1].end == 1.95
    assert all(w.confidence == 0.9 for w in words)
    for a, b in zip(words, words[1:], strict=False):
        assert a.end <= b.start


def test_tokens_to_words_handles_sentencepiece_marker_and_empty() -> None:
    assert tokens_to_words([], [], []) == []
    words = tokens_to_words(["▁hello", "▁world"], [0.0, 0.5], [0.4, 0.9])
    assert [w.text for w in words] == ["hello", "world"]


def test_build_segments_splits_on_sentence_gap_and_channel() -> None:
    words = [
        Word("Hello", 0.0, 0.3),
        Word("there.", 0.4, 0.7),
        Word("How", 1.0, 1.2),
        Word("are", 1.3, 1.4),
        Word("you?", 1.5, 1.8),
        Word("Fine", 4.0, 4.3),  # 2.2 s gap
        Word("thanks", 4.4, 4.8, channel=1),  # channel change
    ]
    segs = build_segments(words)
    assert [s.text for s in segs] == ["Hello there.", "How are you?", "Fine", "thanks"]
    assert segs[3].channel == 1
    assert segs[0].start == 0.0 and segs[0].end == 0.7


def test_build_segments_limits_size() -> None:
    words = [Word(f"w{i}", i * 0.5, i * 0.5 + 0.4) for i in range(130)]
    segs = build_segments(words, max_duration_s=30.0, max_words=60)
    assert all(len(s.words) <= 60 for s in segs)
    assert all(s.end - s.start <= 30.5 for s in segs)
    assert sum(len(s.words) for s in segs) == 130
