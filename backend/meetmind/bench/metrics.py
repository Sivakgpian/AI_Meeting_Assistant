"""Scoring: WER/CER (jiwer), DER/JER (pyannote.metrics), word-timestamp accuracy and term
accuracy. Inputs are plain word lists so the functions are testable on hand-made references."""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from meetmind.bench.normalize import normalize_text, normalize_word
from meetmind.bench.references import SpeakerTurn

DER_COLLAR_S = 0.25


@dataclass(frozen=True, slots=True)
class TimedWord:
    text: str
    start: float
    end: float


@dataclass(frozen=True, slots=True)
class NormToken:
    text: str
    start: float
    end: float
    source: int  # index of the original word
    single: bool  # the original word produced exactly one normalised token


def normalize_words(words: Sequence[TimedWord]) -> list[NormToken]:
    out: list[NormToken] = []
    for i, w in enumerate(words):
        toks = normalize_word(w.text)
        for t in toks:
            out.append(NormToken(t, w.start, w.end, i, len(toks) == 1))
    return out


def _alignment(ref: list[str], hyp: list[str]) -> Any:
    import jiwer

    return jiwer.process_words(" ".join(ref), " ".join(hyp))


def wer_details(ref_words: Sequence[TimedWord], hyp_words: Sequence[TimedWord]) -> dict[str, Any]:
    """WER and CER after normalisation, with the error breakdown."""
    import jiwer

    ref = [t.text for t in normalize_words(ref_words)]
    hyp = [t.text for t in normalize_words(hyp_words)]
    if not ref:
        raise ValueError("reference is empty after normalisation")
    if not hyp:
        return {
            "wer": 1.0,
            "cer": 1.0,
            "substitutions": 0,
            "deletions": len(ref),
            "insertions": 0,
            "hits": 0,
            "ref_words": len(ref),
            "hyp_words": 0,
        }
    out = _alignment(ref, hyp)
    cer = jiwer.cer(" ".join(ref), " ".join(hyp))
    return {
        "wer": round(float(out.wer), 4),
        "cer": round(float(cer), 4),
        "substitutions": int(out.substitutions),
        "deletions": int(out.deletions),
        "insertions": int(out.insertions),
        "hits": int(out.hits),
        "ref_words": len(ref),
        "hyp_words": len(hyp),
    }


def matched_pairs(ref: list[NormToken], hyp: list[NormToken]) -> list[tuple[NormToken, NormToken]]:
    """Reference/hypothesis token pairs the WER alignment marks as correct (`equal`)."""
    if not ref or not hyp:
        return []
    out = _alignment([t.text for t in ref], [t.text for t in hyp])
    pairs = []
    for chunk in out.alignments[0]:
        if chunk.type != "equal":
            continue
        for k in range(chunk.ref_end_idx - chunk.ref_start_idx):
            pairs.append((ref[chunk.ref_start_idx + k], hyp[chunk.hyp_start_idx + k]))
    return pairs


def timestamp_accuracy(
    ref_words: Sequence[TimedWord],
    hyp_words: Sequence[TimedWord],
    thresholds_ms: Sequence[int] = (100, 250),
) -> dict[str, Any]:
    """Share of correctly recognised words whose start time is within each threshold of the
    reference start. Only words that normalise to one token on both sides count (a number
    expanded to several words has no per-token time)."""
    pairs = [
        (r, h)
        for r, h in matched_pairs(normalize_words(ref_words), normalize_words(hyp_words))
        if r.single and h.single
    ]
    if not pairs:
        return {"matched_words": 0, **{f"within_{t}ms": None for t in thresholds_ms}}
    start_err = [abs(h.start - r.start) for r, h in pairs]
    end_err = [abs(h.end - r.end) for r, h in pairs]
    result: dict[str, Any] = {"matched_words": len(pairs)}
    for t in thresholds_ms:
        result[f"within_{t}ms"] = round(sum(e <= t / 1000 for e in start_err) / len(pairs), 4)
    result["median_start_error_ms"] = round(statistics.median(start_err) * 1000, 1)
    result["mean_start_error_ms"] = round(statistics.fmean(start_err) * 1000, 1)
    result["median_end_error_ms"] = round(statistics.median(end_err) * 1000, 1)
    return result


def _occurrences(tokens: list[NormToken], phrase: list[str]) -> list[float]:
    n = len(phrase)
    return [
        tokens[i].start
        for i in range(len(tokens) - n + 1)
        if [t.text for t in tokens[i : i + n]] == phrase
    ]


def term_accuracy(
    ref_words: Sequence[TimedWord],
    hyp_words: Sequence[TimedWord],
    terms: Sequence[str],
    *,
    tolerance_s: float = 2.0,
) -> dict[str, Any]:
    """For every occurrence of a term in the reference, is the term in the hypothesis within
    `tolerance_s` of it? Terms are normalised like the transcripts ("PowerPoint" ->
    "powerpoint"); one hypothesis occurrence matches at most one reference occurrence. Spurious
    hypothesis occurrences are counted as false insertions."""
    ref = normalize_words(ref_words)
    hyp = normalize_words(hyp_words)
    per_term: dict[str, dict[str, int]] = {}
    total = matched = inserted = 0
    for term in terms:
        phrase = normalize_text(term)
        if not phrase:
            continue
        ref_occ = _occurrences(ref, phrase)
        hyp_occ = _occurrences(hyp, phrase)
        used = [False] * len(hyp_occ)
        hits = 0
        for r_start in ref_occ:
            best = None
            for j, h_start in enumerate(hyp_occ):
                if used[j] or abs(h_start - r_start) > tolerance_s:
                    continue
                if best is None or abs(h_start - r_start) < abs(hyp_occ[best] - r_start):
                    best = j
            if best is not None:
                used[best] = True
                hits += 1
        extra = used.count(False)
        per_term[term] = {"reference": len(ref_occ), "recognised": hits, "inserted": extra}
        total += len(ref_occ)
        matched += hits
        inserted += extra
    return {
        "accuracy": round(matched / total, 4) if total else None,
        "occurrences": total,
        "recognised": matched,
        "false_insertions": inserted,
        "per_term": {k: v for k, v in per_term.items() if v["reference"] or v["inserted"]},
    }


def _annotation(turns: Sequence[SpeakerTurn]) -> Any:
    from pyannote.core import Annotation, Segment

    ann = Annotation()
    for n, t in enumerate(turns):
        if t.end > t.start:
            ann[Segment(t.start, t.end), n] = t.speaker
    return ann


def diarization_errors(
    reference: Sequence[SpeakerTurn],
    hypothesis: Sequence[SpeakerTurn],
    *,
    duration_s: float,
    collar_s: float = DER_COLLAR_S,
) -> dict[str, Any]:
    """DER (with components) and JER over [0, duration_s], overlapping speech scored, a
    `collar_s` forgiveness collar around reference boundaries."""
    from pyannote.core import Segment, Timeline
    from pyannote.metrics.diarization import DiarizationErrorRate, JaccardErrorRate

    ref = _annotation(reference)
    hyp = _annotation(hypothesis)
    uem = Timeline([Segment(0.0, duration_s)])
    der = DiarizationErrorRate(collar=collar_s, skip_overlap=False)(
        ref, hyp, uem=uem, detailed=True
    )
    jer = JaccardErrorRate(collar=collar_s, skip_overlap=False)(ref, hyp, uem=uem, detailed=True)
    total = float(der["total"]) or 1.0
    return {
        "der": round(float(der["diarization error rate"]), 4),
        "false_alarm": round(float(der["false alarm"]) / total, 4),
        "missed_detection": round(float(der["missed detection"]) / total, 4),
        "confusion": round(float(der["confusion"]) / total, 4),
        "scored_speech_s": round(float(der["total"]), 2),
        "jer": round(float(jer["jaccard error rate"]), 4),
        "collar_s": collar_s,
        "skip_overlap": False,
        "reference_speakers": len({t.speaker for t in reference}),
        "hypothesis_speakers": len({t.speaker for t in hypothesis}),
    }
