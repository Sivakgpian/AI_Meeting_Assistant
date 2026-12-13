"""Text normalisation applied identically to reference and hypothesis before WER/CER scoring.

Steps, per word (so every normalised token keeps the timing of the word it came from):

1. Unicode NFKC, lowercase, typographic apostrophes to `'`.
2. Numbers become words: `25` -> `twenty five`, `3.5` -> `three point five`, `1,200` ->
   `one thousand two hundred`, `2nd` -> `second`, `40%` -> `forty percent`,
   `€25` / `$25` / `£25` -> `twenty five euros|dollars|pounds`.
3. Hyphens and slashes split words (`twenty-five` -> `twenty five`, `e-mail` -> `e mail`), after
   hyphenated fillers (`mm-hmm`, `uh-huh`) have been recognised.
4. All punctuation is removed except apostrophes inside a word (`I'm`, `don't` stay).
5. Spelling variants: `ok` -> `okay`, `alright` -> `all right`, `'cause` -> `because`.
6. Fillers and backchannels are removed on both sides: um, uh, uhm, umm, er, erm, ah, hmm, hm,
   mm, mmm, mhm, mm-hmm, uh-huh.

The goal is to score recognition of the words, not formatting conventions that differ between
the AMI transcription guidelines and the ASR model's output style.
"""

from __future__ import annotations

import re
import unicodedata

FILLERS = frozenset(
    {
        "um",
        "uh",
        "uhm",
        "umm",
        "er",
        "erm",
        "ah",
        "hmm",
        "hm",
        "mm",
        "mmm",
        "mhm",
        "mm-hmm",
        "mmhmm",
        "uh-huh",
        "uhhuh",
    }
)
VARIANTS: dict[str, tuple[str, ...]] = {
    "ok": ("okay",),
    "alright": ("all", "right"),
    "'cause": ("because",),
    "cause'": ("because",),
}

_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
).split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_SCALES = ((1_000_000_000, "billion"), (1_000_000, "million"), (1_000, "thousand"))
_ORDINAL_WORDS = {
    "one": "first",
    "two": "second",
    "three": "third",
    "five": "fifth",
    "eight": "eighth",
    "nine": "ninth",
    "twelve": "twelfth",
}
_CURRENCY = {"$": "dollars", "€": "euros", "£": "pounds"}

_CURRENCY_RE = re.compile(r"^([$€£])(\d[\d,]*(?:\.\d+)?)$")
_PERCENT_RE = re.compile(r"^(\d[\d,]*(?:\.\d+)?)%$")
_ORDINAL_RE = re.compile(r"^(\d+)(st|nd|rd|th)$")
_NUMBER_RE = re.compile(r"^\d[\d,]*(?:\.\d+)?$")
_KEEP_RE = re.compile(r"[^a-z0-9' ]+")


def int_to_words(n: int) -> str:
    """English cardinal words for 0 <= n < 10**12 ("one hundred twenty three")."""
    if n < 0:
        return "minus " + int_to_words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        tens, rest = divmod(n, 10)
        return _TENS[tens] + ("" if rest == 0 else " " + _ONES[rest])
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        return _ONES[hundreds] + " hundred" + ("" if rest == 0 else " " + int_to_words(rest))
    for value, name in _SCALES:
        if n >= value:
            head, rest = divmod(n, value)
            return int_to_words(head) + " " + name + ("" if rest == 0 else " " + int_to_words(rest))
    raise AssertionError("unreachable")


def ordinal_words(n: int) -> str:
    words = int_to_words(n).split()
    last = words[-1]
    if last in _ORDINAL_WORDS:
        words[-1] = _ORDINAL_WORDS[last]
    elif last.endswith("y"):
        words[-1] = last[:-1] + "ieth"
    else:
        words[-1] = last + "th"
    return " ".join(words)


def number_words(text: str) -> str:
    """`"1,200"` -> `"one thousand two hundred"`, `"3.5"` -> `"three point five"`."""
    whole, _, frac = text.replace(",", "").partition(".")
    words = int_to_words(int(whole)) if whole else "zero"
    if frac:
        words += " point " + " ".join(_ONES[int(d)] for d in frac)
    return words


def _expand_numbers(token: str) -> str:
    m = _CURRENCY_RE.match(token)
    if m:
        return f"{number_words(m.group(2))} {_CURRENCY[m.group(1)]}"
    m = _PERCENT_RE.match(token)
    if m:
        return f"{number_words(m.group(1))} percent"
    m = _ORDINAL_RE.match(token)
    if m:
        return ordinal_words(int(m.group(1)))
    if _NUMBER_RE.match(token):
        return number_words(token)
    return token


def normalize_word(word: str) -> list[str]:
    """Normalised tokens for one transcript word (zero, one or several)."""
    text = unicodedata.normalize("NFKC", word).lower().replace("’", "'").replace("`", "'")
    text = text.strip()
    # Strip sentence punctuation around the word so "25," and "(40%)" still parse as numbers.
    core = text.strip('.,!?;:"()[]{}<>')
    if core in FILLERS:
        return []
    out: list[str] = []
    for part in re.split(r"[\s/]+", core):
        if not part:
            continue
        part = _expand_numbers(part.strip('.,!?;:"()[]{}<>'))
        for piece in re.split(r"[-‐-―]+| ", part):
            piece = _KEEP_RE.sub("", piece)
            if piece in VARIANTS:
                out.extend(VARIANTS[piece])
                continue
            piece = piece.strip("'")
            if piece in VARIANTS:
                out.extend(VARIANTS[piece])
                continue
            if not piece or piece in FILLERS:
                continue
            out.append(piece)
    return out


def normalize_text(text: str) -> list[str]:
    """Normalised tokens of a whole text (whitespace-separated words)."""
    return [tok for word in text.split() for tok in normalize_word(word)]
