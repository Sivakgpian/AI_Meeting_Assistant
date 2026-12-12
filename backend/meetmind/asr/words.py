"""Turn subword tokens with timestamps into words. Shared by ONNX/NeMo-style backends whose
tokenizers mark word starts with a leading space (SentencePiece)."""

from __future__ import annotations

import math
from collections.abc import Sequence

from meetmind.asr.types import Word


def tokens_to_words(
    tokens: Sequence[str],
    starts: Sequence[float],
    ends: Sequence[float] | None,
    logprobs: Sequence[float] | None = None,
    *,
    min_word_s: float = 0.04,
) -> list[Word]:
    words: list[Word] = []
    cur_text = ""
    cur_start = 0.0
    cur_end = 0.0
    cur_lp: list[float] = []

    def flush() -> None:
        nonlocal cur_text, cur_lp
        text = cur_text.strip()
        if text:
            end = max(cur_end, cur_start + min_word_s)
            conf = round(math.exp(sum(cur_lp) / len(cur_lp)), 4) if cur_lp else None
            words.append(Word(text, round(cur_start, 3), round(end, 3), conf))
        cur_text = ""
        cur_lp = []

    for i, tok in enumerate(tokens):
        start = float(starts[i]) if i < len(starts) else cur_end
        end = float(ends[i]) if ends is not None and i < len(ends) else start
        is_word_start = tok.startswith(" ") or tok.startswith("▁") or not cur_text
        if is_word_start and cur_text:
            flush()
        if not cur_text:
            cur_start = start
        cur_text += tok.replace("▁", " ")
        cur_end = max(cur_end, end) if cur_text.strip() else end
        if logprobs is not None and i < len(logprobs):
            cur_lp.append(float(logprobs[i]))
    flush()
    # Guarantee monotonic, non-overlapping words.
    for i in range(1, len(words)):
        if words[i].start < words[i - 1].end:
            words[i].start = words[i - 1].end
            if words[i].end < words[i].start + min_word_s:
                words[i].end = words[i].start + min_word_s
    return words
