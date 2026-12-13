"""Evidence verification: every quote the model attributes to the transcript must actually be
there. Fuzzy alignment tolerates small ASR/punctuation differences; anything below the
threshold is kept but flagged `unverified` so the UI can show it as such."""

from __future__ import annotations

import re
from dataclasses import dataclass

from rapidfuzz import fuzz

from meetmind.intelligence.transcript import TranscriptIndex

VERIFY_THRESHOLD = 82.0
MAX_QUOTE_CHARS = 400
_WS = re.compile(r"\s+")


@dataclass(slots=True)
class EvidenceMatch:
    verified: bool
    score: float
    start_s: float | None
    end_s: float | None


def _normalise(text: str) -> str:
    return _WS.sub(" ", text).strip().lower()


def verify_quote(quote: str, index: TranscriptIndex) -> EvidenceMatch:
    """Locate `quote` in the transcript text; `start_s`/`end_s` are the spoken times when found."""
    needle = _normalise(quote)[:MAX_QUOTE_CHARS]
    if len(needle) < 8 or not index.text:
        return EvidenceMatch(False, 0.0, None, None)
    haystack = index.text.lower()
    if len(haystack) != len(index.text):  # exotic case folding changed offsets; stay exact
        haystack = index.text
    alignment = fuzz.partial_ratio_alignment(needle, haystack)
    if alignment is None:
        return EvidenceMatch(False, 0.0, None, None)
    score = float(alignment.score)
    if score < VERIFY_THRESHOLD:
        return EvidenceMatch(False, round(score, 1), None, None)
    start_s, end_s = index.locate(alignment.dest_start, alignment.dest_end)
    return EvidenceMatch(True, round(score, 1), start_s, end_s)
