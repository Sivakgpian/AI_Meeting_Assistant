"""Glossary correction engine (pure functions, no I/O).

Given the words of a transcript and the organisation's glossary, find spans the recogniser got
wrong and replace them with the canonical term:

1. Exact pass: a word sequence equal to the term or to one of its known misrecognitions
   (aliases) is replaced. Comparison ignores case unless the term is case-sensitive and ignores
   sentence punctuation at word edges. A case-insensitive term written in the wrong case
   ("kubernetes") is restored to its canonical spelling ("Kubernetes").
2. Fuzzy pass (case-insensitive terms of at least `MIN_FUZZY_CHARS` letters/digits only): windows
   of 1-4 consecutive words are compared with the term after removing case, spaces and
   punctuation ("kubernetis" vs "Kubernetes") using rapidfuzz's normalised Indel similarity. A
   window is accepted only above `FUZZY_THRESHOLD` and when its length is close to the term's.
   Windows that already contain the correctly spelled term plus more ("remote controls",
   "um remote control") are left alone, and several words are joined into a shorter term only
   when the letters match exactly ("Power Point" -> "PowerPoint", but never "market in" ->
   "marketing"). Candidates are taken best score first.

Rules that keep corrections safe:
- windows never cross segment (speaker turn) boundaries;
- a word claimed by one match (including an already correct occurrence of a term) is never
  touched by another;
- a replaced span keeps the start of its first word and the end of its last word; when the term
  has as many words as the span, every word keeps its own timing;
- leading punctuation of the first word and trailing punctuation of the last word are kept.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from rapidfuzz import fuzz, process

FUZZY_THRESHOLD = 87.0  # rapidfuzz ratio (0-100); one substitution passes only from 8 letters
MIN_FUZZY_CHARS = 5  # shorter terms are corrected through exact aliases only
MAX_WINDOW = 4  # longest word window compared by the fuzzy pass
MAX_EXTRA_WORDS = 2  # a fuzzy window may have at most this many words more than the term
LENGTH_TOLERANCE = 0.25  # fuzzy window length within +-25 % of the term (letters/digits)
MAX_ALIAS_WORDS = 8
WINDOW_BATCH = 4000  # windows scored per rapidfuzz cdist call (bounds memory)

ENGINE_VERSION = 2  # bumped when matching rules change: stored corrections become stale

_EDGE_PUNCT = set(".,!?;:\"'()[]{}<>«»“”‘’…–—-")  # sentence punctuation, typographic quotes
_NON_ALNUM = re.compile(r"[\W_]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class Term:
    """One glossary entry: the canonical spelling and known misrecognitions."""

    text: str
    aliases: tuple[str, ...] = ()
    case_sensitive: bool = False
    id: str | None = None


@dataclass(frozen=True, slots=True)
class Token:
    """A transcript word. `segment` is the index of the segment (turn) it belongs to."""

    text: str
    start: float
    end: float
    segment: int = 0
    confidence: float | None = None
    channel: int | None = None


@dataclass(frozen=True, slots=True)
class Correction:
    first: int  # index of the first replaced token
    last: int  # index of the last replaced token (inclusive)
    original: str  # replaced words as they were, joined by spaces
    replacement: str  # new text, edge punctuation preserved
    term: str
    term_id: str | None
    score: float  # 100 for exact matches, the rapidfuzz ratio for fuzzy ones
    method: str  # "alias" | "case" | "fuzzy"
    segment: int
    start: float
    end: float

    def to_json(self) -> dict[str, object]:
        return {
            "term": self.term,
            "term_id": self.term_id,
            "original": self.original,
            "replacement": self.replacement,
            "score": round(self.score, 1),
            "method": self.method,
            "segment_idx": self.segment,
            "first_word": self.first,
            "last_word": self.last,
            "start_s": round(self.start, 3),
            "end_s": round(self.end, 3),
        }


def split_edges(text: str) -> tuple[str, str, str]:
    """`"(Kubernetes),"` -> `("(", "Kubernetes", "),")`. Only sentence punctuation is stripped,
    so `C++`, `C#` and `Node.js` keep their characters."""
    lo, hi = 0, len(text)
    while lo < hi and text[lo] in _EDGE_PUNCT:
        lo += 1
    while hi > lo and text[hi - 1] in _EDGE_PUNCT:
        hi -= 1
    return text[:lo], text[lo:hi], text[hi:]


def fuzzy_key(text: str) -> str:
    """Letters and digits only, case-folded: `"Post-gress SQL"` -> `"postgresssql"`."""
    return _NON_ALNUM.sub("", text.casefold())


def _word_keys(phrase: str, case_sensitive: bool) -> tuple[str, ...]:
    keys = []
    for part in phrase.split():
        core = split_edges(part)[1]
        if core:
            keys.append(core if case_sensitive else core.casefold())
    return tuple(keys)


@dataclass(slots=True)
class _Variant:
    term: Term
    is_term: bool  # the canonical spelling itself (a case-only difference is a "case" fix)


def _variant_tables(
    terms: Sequence[Term],
) -> tuple[dict[tuple[str, ...], _Variant], dict[tuple[str, ...], _Variant], int]:
    """Lookup tables for the exact pass: case-sensitive and case-insensitive word-key tuples.
    Terms are visited longest first so a longer canonical term wins a key collision."""
    sensitive: dict[tuple[str, ...], _Variant] = {}
    insensitive: dict[tuple[str, ...], _Variant] = {}
    longest = 1
    for term in sorted(terms, key=lambda t: (-len(t.text), t.text)):
        table = sensitive if term.case_sensitive else insensitive
        for phrase, is_term in [(term.text, True), *((a, False) for a in term.aliases)]:
            key = _word_keys(phrase, term.case_sensitive)
            if not key or len(key) > MAX_ALIAS_WORDS:
                continue
            longest = max(longest, len(key))
            table.setdefault(key, _Variant(term, is_term))
    return sensitive, insensitive, longest


def _replacement_text(tokens: Sequence[Token], first: int, last: int, term: str) -> str:
    lead, core, _ = split_edges(tokens[first].text)
    trail = split_edges(tokens[last].text)[2]
    if term[:1].islower() and core[:1].isupper() and term == term.lower():
        # An all-lowercase term ("remote control") replacing a capitalised sentence start
        # keeps the capital: "Remote controller." -> "Remote control."
        term = term[:1].upper() + term[1:]
    return f"{lead}{term}{trail}"


def _make_correction(
    tokens: Sequence[Token], first: int, last: int, term: Term, score: float, method: str
) -> Correction | None:
    """The correction replacing tokens[first..last] with `term`, or None when that would not
    change the text (the words already read as the term)."""
    span = tokens[first : last + 1]
    original = " ".join(t.text for t in span)
    replacement = _replacement_text(tokens, first, last, term.text)
    if replacement == original:
        return None
    return Correction(
        first=first,
        last=last,
        original=original,
        replacement=replacement,
        term=term.text,
        term_id=term.id,
        score=score,
        method=method,
        segment=tokens[first].segment,
        start=span[0].start,
        end=span[-1].end,
    )


def find_corrections(
    tokens: Sequence[Token],
    terms: Iterable[Term],
    *,
    threshold: float = FUZZY_THRESHOLD,
) -> list[Correction]:
    """All corrections for `tokens`, sorted by position. Spans never overlap."""
    term_list = [t for t in terms if t.text.strip()]
    if not tokens or not term_list:
        return []
    cores = [split_edges(t.text)[1] for t in tokens]
    claimed = [False] * len(tokens)
    found: list[Correction] = []

    def run_ok(i: int, n: int) -> bool:
        """Tokens i..i+n-1 exist, are unclaimed, non-empty and share one segment."""
        if i + n > len(tokens):
            return False
        seg = tokens[i].segment
        return all(
            not claimed[k] and cores[k] and tokens[k].segment == seg for k in range(i, i + n)
        )

    # 1. Exact pass (aliases and the canonical spelling), longest match first at each position.
    sensitive, insensitive, longest = _variant_tables(term_list)
    i = 0
    while i < len(tokens):
        matched = 0
        for n in range(min(longest, len(tokens) - i), 0, -1):
            if not run_ok(i, n):
                continue
            window = cores[i : i + n]
            variant = sensitive.get(tuple(window)) or insensitive.get(
                tuple(c.casefold() for c in window)
            )
            if variant is None:
                continue
            for k in range(i, i + n):
                claimed[k] = True
            term = variant.term
            # A case-only difference is fixed for proper nouns and acronyms ("kubernetes" ->
            # "Kubernetes"); an all-lowercase term accepts any casing ("Remote control").
            case_fix = variant.is_term and term.text != term.text.lower()
            if not variant.is_term or case_fix:
                corr = _make_correction(
                    tokens, i, i + n - 1, term, 100.0, "case" if variant.is_term else "alias"
                )
                if corr is not None:
                    found.append(corr)
            matched = n
            break
        i += matched or 1

    # 2. Fuzzy pass on what is left.
    fuzzy_terms = [
        t for t in term_list if not t.case_sensitive and len(fuzzy_key(t.text)) >= MIN_FUZZY_CHARS
    ]
    if fuzzy_terms:
        found.extend(_fuzzy_pass(tokens, cores, claimed, fuzzy_terms, threshold))
    found.sort(key=lambda c: c.first)
    return found


def _fuzzy_pass(
    tokens: Sequence[Token],
    cores: list[str],
    claimed: list[bool],
    terms: list[Term],
    threshold: float,
) -> list[Correction]:
    term_keys = [fuzzy_key(t.text) for t in terms]
    term_words = [len(t.text.split()) for t in terms]
    max_n = min(MAX_WINDOW, max(term_words) + MAX_EXTRA_WORDS)
    windows: list[tuple[int, int, str]] = []  # (first, n, key)
    for i in range(len(tokens)):
        if claimed[i] or not cores[i]:
            continue
        key = ""
        for n in range(1, max_n + 1):
            k = i + n - 1
            if k >= len(tokens) or claimed[k] or not cores[k]:
                break
            if tokens[k].segment != tokens[i].segment:
                break
            key += fuzzy_key(cores[k])
            if key:
                windows.append((i, n, key))

    candidates: list[tuple[float, int, int, int, int]] = []  # score, len diff, n, first, term
    for lo in range(0, len(windows), WINDOW_BATCH):
        batch = windows[lo : lo + WINDOW_BATCH]
        scores = process.cdist(
            [w[2] for w in batch],
            term_keys,
            scorer=fuzz.ratio,
            score_cutoff=threshold,
            dtype="float32",
            workers=1,
        )
        rows, cols = scores.nonzero()
        for r, c in zip(rows.tolist(), cols.tolist(), strict=True):
            first, n, key = batch[r]
            tkey = term_keys[c]
            diff = abs(len(key) - len(tkey))
            if diff > max(1, round(LENGTH_TOLERANCE * len(tkey))):
                continue
            if n > term_words[c] + MAX_EXTRA_WORDS:
                continue
            if key == tkey:
                pass  # spacing, case or punctuation only: "Power Point", "kickoff meeting"
            elif tkey in key:
                # The window already holds the correctly spelled term plus more: an inflected or
                # derived form ("controls", "controller") or a neighbouring word ("um remote
                # controls"). Benchmark finding (docs/BENCHMARKS.md): never rewrite these.
                continue
            elif n > term_words[c]:
                # Joining several words into a shorter term is accepted only when the letters
                # match exactly (above). "market in" -> "marketing" scored 94 but was a false
                # correction; misrecognitions that split and misspell a term need an alias.
                continue
            candidates.append((float(scores[r, c]), diff, n, first, c))

    out: list[Correction] = []
    for score, _diff, n, first, c in sorted(candidates, key=lambda x: (-x[0], x[1], x[2], x[3])):
        if any(claimed[k] for k in range(first, first + n)):
            continue
        for k in range(first, first + n):
            claimed[k] = True
        corr = _make_correction(tokens, first, first + n - 1, terms[c], score, "fuzzy")
        if corr is not None:  # None: the words already read as the term
            out.append(corr)
    return out


def apply_corrections(tokens: Sequence[Token], corrections: Sequence[Correction]) -> list[Token]:
    """New token list with every correction applied (corrections must not overlap).

    When the term has as many words as the replaced span, each new word keeps the timing and
    confidence of the word it replaces. Otherwise the span [start of first, end of last] is split
    across the term's words in proportion to their length, and confidence becomes the lowest of
    the replaced words."""
    by_first = {c.first: c for c in corrections}
    out: list[Token] = []
    i = 0
    while i < len(tokens):
        corr = by_first.get(i)
        if corr is None:
            out.append(tokens[i])
            i += 1
            continue
        span = list(tokens[corr.first : corr.last + 1])
        words = corr.replacement.split()
        if len(words) == len(span):
            out.extend(replace(tok, text=w) for tok, w in zip(span, words, strict=True))
        else:
            start, end = span[0].start, span[-1].end
            confs = [t.confidence for t in span if t.confidence is not None]
            weights = [max(len(w), 1) for w in words]
            total = sum(weights)
            cursor = start
            for n, (w, weight) in enumerate(zip(words, weights, strict=True)):
                stop = end if n == len(words) - 1 else cursor + (end - start) * weight / total
                out.append(
                    Token(
                        text=w,
                        start=round(cursor, 3),
                        end=round(stop, 3),
                        segment=span[0].segment,
                        confidence=min(confs) if confs else None,
                        channel=span[0].channel,
                    )
                )
                cursor = stop
        i = corr.last + 1
    return out


def correct_tokens(
    tokens: Sequence[Token], terms: Iterable[Term], *, threshold: float = FUZZY_THRESHOLD
) -> tuple[list[Token], list[Correction]]:
    corrections = find_corrections(tokens, terms, threshold=threshold)
    if not corrections:
        return list(tokens), []
    return apply_corrections(tokens, corrections), corrections


def terms_fingerprint(terms: Iterable[Term]) -> str:
    """Stable hash of the glossary content (order-independent) plus the engine settings, used to
    decide whether a stored corrected version still matches the current glossary."""
    import hashlib
    import json

    payload = sorted((t.text, sorted(t.aliases), t.case_sensitive) for t in terms if t.text.strip())
    blob = json.dumps(
        {
            "terms": payload,
            "engine": ENGINE_VERSION,
            "threshold": FUZZY_THRESHOLD,
            "min_chars": MIN_FUZZY_CHARS,
            "window": MAX_WINDOW,
        },
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()
