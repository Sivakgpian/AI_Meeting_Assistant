"""Pure helpers of the pyannote backend (no model, no torch): `_make_exclusive` and
`_ProgressHook`. The module imports only numpy/soundfile at import time."""

from __future__ import annotations

import pytest

from meetmind.diarization.backends.pyannote_community1 import _make_exclusive, _ProgressHook
from meetmind.diarization.types import DiarSegment


def _seg(start: float, end: float, speaker: str) -> DiarSegment:
    return DiarSegment(start, end, speaker)


def _tuples(segs: list[DiarSegment]) -> list[tuple[float, float, str]]:
    return [(s.start, s.end, s.speaker) for s in segs]


def _assert_exclusive(segs: list[DiarSegment]) -> None:
    assert all(s.end > s.start for s in segs)
    for a, b in zip(segs, segs[1:], strict=False):
        assert a.end <= b.start


# --- _make_exclusive -------------------------------------------------------------------------


def test_make_exclusive_nested_keeps_enclosing_tail() -> None:
    src = [_seg(0.0, 60.0, "A"), _seg(10.0, 12.0, "B")]
    out = _make_exclusive(src)
    assert _tuples(out) == [(0.0, 11.0, "A"), (11.0, 12.0, "B"), (12.0, 60.0, "A")]
    _assert_exclusive(out)
    assert _tuples(src) == [(0.0, 60.0, "A"), (10.0, 12.0, "B")]  # input untouched
    assert all(o is not s for o in out for s in src)


def test_make_exclusive_partial_splits_at_midpoint() -> None:
    out = _make_exclusive([_seg(0.0, 5.0, "A"), _seg(3.0, 8.0, "B")])
    assert _tuples(out) == [(0.0, 4.0, "A"), (4.0, 8.0, "B")]
    _assert_exclusive(out)


def test_make_exclusive_chained_overlaps() -> None:
    out = _make_exclusive([_seg(0.0, 10.0, "A"), _seg(8.0, 20.0, "B"), _seg(18.0, 30.0, "C")])
    assert _tuples(out) == [(0.0, 9.0, "A"), (9.0, 19.0, "B"), (19.0, 30.0, "C")]
    _assert_exclusive(out)


def test_make_exclusive_segment_overlapping_emitted_tail() -> None:
    out = _make_exclusive([_seg(0.0, 60.0, "A"), _seg(10.0, 12.0, "B"), _seg(11.5, 13.0, "C")])
    assert _tuples(out) == [
        (0.0, 11.0, "A"),
        (11.0, 12.0, "B"),
        (12.0, 12.5, "A"),
        (12.5, 13.0, "C"),
        (13.0, 60.0, "A"),
    ]
    _assert_exclusive(out)


def test_make_exclusive_segment_inside_earlier_nested_region() -> None:
    out = _make_exclusive([_seg(0.0, 10.0, "A"), _seg(2.0, 8.0, "B"), _seg(3.0, 4.0, "C")])
    assert _tuples(out) == [
        (0.0, 3.5, "A"),
        (3.5, 4.0, "C"),
        (4.0, 5.0, "A"),
        (5.0, 8.0, "B"),
        (8.0, 10.0, "A"),
    ]
    _assert_exclusive(out)


def test_make_exclusive_passthrough_cases() -> None:
    assert _make_exclusive([]) == []
    out = _make_exclusive([_seg(5.0, 6.0, "B"), _seg(0.0, 1.0, "A"), _seg(1.0, 2.0, "C")])
    assert _tuples(out) == [
        (0.0, 1.0, "A"),
        (1.0, 2.0, "C"),
        (5.0, 6.0, "B"),
    ]  # sorted, touching kept
    assert _make_exclusive([_seg(1.0, 1.0, "A"), _seg(2.0, 3.0, "B")]) == [_seg(2.0, 3.0, "B")]


# --- _ProgressHook ---------------------------------------------------------------------------


def _run_pyannote_sequence(hook: _ProgressHook, *, seg_chunks: int, emb_batches: int) -> None:
    """The call order of pyannote.audio 4.2 SpeakerDiarization.apply()."""
    for i in range(seg_chunks + 1):
        hook("segmentation", None, file=None, total=seg_chunks, completed=i)
    hook("segmentation", object())
    hook("speaker_counting", 2)
    hook("embeddings", None, file=None, total=emb_batches, completed=0)
    for i in range(1, emb_batches + 1):
        hook("embeddings", object(), file=None, total=emb_batches, completed=i)
    hook("embeddings", object())
    hook("discrete_diarization", object())


def test_progress_hook_reports_every_step_in_pyannote_order() -> None:
    calls: list[tuple[float, str | None]] = []
    hook = _ProgressHook(lambda pct, msg: calls.append((pct, msg)))
    _run_pyannote_sequence(hook, seg_chunks=3, emb_batches=4)
    pcts = [p for p, _ in calls]
    assert pcts == sorted(pcts)
    assert list(dict.fromkeys(m for _, m in calls)) == [
        "Diarization: segmentation",
        "Diarization: speaker counting",
        "Diarization: embeddings",
        "Diarization: discrete diarization",
    ]
    emb = [p for p, m in calls if m == "Diarization: embeddings"]
    assert len(emb) == 5  # start plus one per batch; the final no-total call adds nothing
    assert emb[0] == pytest.approx(0.47) and emb[-1] == pytest.approx(0.92)
    assert pcts[-1] == pytest.approx(0.98)


def test_progress_hook_gates_small_updates_but_forwards_new_steps() -> None:
    calls: list[tuple[float, str | None]] = []
    hook = _ProgressHook(lambda pct, msg: calls.append((pct, msg)))
    hook("embeddings", None, total=100, completed=50)
    hook("embeddings", None, total=100, completed=51)  # +0.0045: gated
    assert len(calls) == 1 and calls[0][0] == pytest.approx(0.695)
    hook("speaker_counting", 2)  # new step is always forwarded, but never backwards
    assert len(calls) == 2
    assert calls[1] == (pytest.approx(0.695), "Diarization: speaker counting")
    hook("some_future_step", None)
    assert calls[-1] == (pytest.approx(0.98), "Diarization: some future step")
