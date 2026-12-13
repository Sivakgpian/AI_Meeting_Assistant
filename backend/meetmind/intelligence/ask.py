"""Ask: answer a question about one meeting from transcript excerpts, streaming the answer and
returning the [mm:ss] citations it used. Excerpt selection is lexical (token-set similarity to
the question plus neighbouring lines); Phase 4 adds full-text search."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass

from rapidfuzz import fuzz

from meetmind.intelligence import prompts
from meetmind.intelligence.providers.base import LLMProvider
from meetmind.intelligence.transcript import (
    Line,
    estimate_tokens,
    mmss,
    parse_mmss,
    render,
)

NEIGHBOURS = 1
MIN_SCORE = 25.0
_CITATION = re.compile(r"\[((?:\d{1,2}:)?\d{1,3}:\d{2})\]")


@dataclass(slots=True)
class Citation:
    start_s: float
    label: str


def select_excerpts(lines: list[Line], question: str, budget_tokens: int) -> list[Line]:
    """Lines most related to the question (with neighbours), chronological, within budget.
    The whole transcript is used when it fits."""
    if estimate_tokens(render(lines)) <= budget_tokens:
        return lines
    scored = sorted(
        ((fuzz.token_set_ratio(question, line.text), i) for i, line in enumerate(lines)),
        reverse=True,
    )
    chosen: set[int] = set()
    used = 0
    for score, i in scored:
        if score < MIN_SCORE and chosen:
            break
        window = range(max(0, i - NEIGHBOURS), min(len(lines), i + NEIGHBOURS + 1))
        cost = sum(estimate_tokens(render([lines[j]])) + 1 for j in window if j not in chosen)
        if used + cost > budget_tokens:
            continue
        chosen.update(window)
        used += cost
    return [lines[i] for i in sorted(chosen)]


def parse_citations(answer: str, duration_s: float | None) -> list[Citation]:
    seen: set[float] = set()
    out: list[Citation] = []
    for label in _CITATION.findall(answer):
        seconds = parse_mmss(label)
        if seconds is None or seconds in seen:
            continue
        if duration_s and seconds > duration_s + 1:
            continue
        seen.add(seconds)
        out.append(Citation(start_s=float(seconds), label=mmss(seconds)))
    return out


async def stream_answer(
    provider: LLMProvider,
    *,
    header: str,
    overview: str | None,
    lines: list[Line],
    question: str,
    budget_tokens: int,
    max_tokens: int,
) -> AsyncIterator[str]:
    excerpts = select_excerpts(lines, question, budget_tokens)
    user = prompts.ask_user(header, overview, render(excerpts), question)
    async for piece in provider.stream_text(
        system=prompts.ASK_SYSTEM, user=user, max_tokens=max_tokens
    ):
        yield piece
