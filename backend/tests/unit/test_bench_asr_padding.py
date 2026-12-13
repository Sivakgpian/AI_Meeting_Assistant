"""Chunk padding in the Parakeet ONNX backend (Phase 8 finding): word times are shifted back by
the leading pad and clamped to the real chunk."""

from __future__ import annotations

from meetmind.asr.backends.parakeet_onnx import CHUNK_PAD_S, _unpad
from meetmind.asr.types import Word


def test_unpad_shifts_and_clamps_word_times() -> None:
    words = [
        Word("early", 0.2, 0.6, 0.9),  # starts inside the leading pad
        Word("mid", 1.5, 1.9, 0.8),
        Word("late", 3.3, 3.8, 0.7),  # runs into the trailing pad
    ]
    out = _unpad(words, CHUNK_PAD_S, duration_s=3.0)
    assert [(w.text, w.start, w.end) for w in out] == [
        ("early", 0.0, 0.1),
        ("mid", 1.0, 1.4),
        ("late", 2.8, 3.0),
    ]
    assert [w.confidence for w in out] == [0.9, 0.8, 0.7]
    assert all(0.0 <= w.start <= w.end <= 3.0 for w in out)
