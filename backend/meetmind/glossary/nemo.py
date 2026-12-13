"""Key-phrase file for NeMo GPU phrase boosting (Phase 8 NeMo path, `worker-nemo` image).

NeMo's boosting tree reads `boosting_tree.key_phrases_file`: plain UTF-8 text, one phrase per
line, up to about 20,000 phrases. Only canonical terms are written: aliases are known
misrecognitions, and boosting them would make the decoder produce the wrong spelling.
"""

from __future__ import annotations

from collections.abc import Iterable

from meetmind.glossary.engine import Term

MAX_NEMO_PHRASES = 20_000


def nemo_key_phrases(terms: Iterable[Term]) -> list[str]:
    """Canonical spellings, whitespace-normalised, de-duplicated case-insensitively (the first
    spelling wins), sorted for stable diffs."""
    seen: dict[str, str] = {}
    for term in terms:
        phrase = " ".join(term.text.split())
        if phrase and phrase.casefold() not in seen:
            seen[phrase.casefold()] = phrase
    return sorted(seen.values(), key=str.casefold)[:MAX_NEMO_PHRASES]


def render_key_phrases(terms: Iterable[Term]) -> str:
    phrases = nemo_key_phrases(terms)
    return "\n".join(phrases) + ("\n" if phrases else "")
