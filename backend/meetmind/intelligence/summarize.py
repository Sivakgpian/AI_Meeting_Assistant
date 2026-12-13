"""Map-reduce summarisation. A meeting that fits the context window is summarised in one call;
longer ones are split at turn boundaries, each part extracted into notes, and the notes merged
(hierarchically when even the notes are too long)."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from meetmind.core.logging import get_logger
from meetmind.intelligence import prompts
from meetmind.intelligence.providers.base import LLMError, LLMProvider
from meetmind.intelligence.schemas import ChunkNotesLLM, MeetingIntelligenceLLM, llm_schema
from meetmind.intelligence.transcript import Line, chunk_lines, estimate_tokens, render

log = get_logger(__name__)

ProgressFn = Callable[[float, str], Awaitable[None]]

# Tokens reserved for the system prompt, header and JSON scaffolding.
PROMPT_OVERHEAD_TOKENS = 1200
MAX_SINGLE_PASS_RETRIES = 1


@dataclass(slots=True)
class SummaryRun:
    result: MeetingIntelligenceLLM
    tokens_in: int = 0
    tokens_out: int = 0
    calls: int = 0
    chunks: int = 1
    duration_s: float = 0.0
    notes: list[dict[str, Any]] = field(default_factory=list)


class Summarizer:
    def __init__(
        self,
        provider: LLMProvider,
        *,
        num_ctx: int,
        max_output_tokens: int,
        progress: ProgressFn | None = None,
    ) -> None:
        self._provider = provider
        self._max_output = max_output_tokens
        self._input_budget = max(1500, num_ctx - max_output_tokens - PROMPT_OVERHEAD_TOKENS)
        self._progress = progress
        self._tokens_in = 0
        self._tokens_out = 0
        self._calls = 0

    async def run(self, header: str, lines: list[Line]) -> SummaryRun:
        t0 = time.perf_counter()
        full = render(lines)
        if estimate_tokens(full) <= self._input_budget:
            await self._report(0.05, "Summarizing the meeting")
            result = await self._single_pass(header, full)
            return self._finish(result, chunks=1, t0=t0)

        chunks = chunk_lines(lines, self._input_budget)
        notes: list[dict[str, Any]] = []
        for i, chunk in enumerate(chunks, start=1):
            await self._report(
                0.05 + 0.7 * (i - 1) / len(chunks), f"Reading part {i}/{len(chunks)}"
            )
            data = await self._structured(
                prompts.CHUNK_SYSTEM,
                prompts.chunk_user(header, i, len(chunks), render(chunk)),
                ChunkNotesLLM,
            )
            notes.append(data.model_dump())
        await self._report(0.8, "Merging notes")
        merged = await self._reduce(header, notes)
        run = self._finish(merged, chunks=len(chunks), t0=t0)
        run.notes = notes
        return run

    async def _single_pass(self, header: str, transcript: str) -> MeetingIntelligenceLLM:
        return await self._structured(
            prompts.SUMMARY_SYSTEM, prompts.summary_user(header, transcript), MeetingIntelligenceLLM
        )

    async def _reduce(self, header: str, notes: list[dict[str, Any]]) -> MeetingIntelligenceLLM:
        """Merge notes; when they do not fit, merge groups into intermediate notes first."""
        groups = _group_by_budget(notes, self._input_budget)
        if len(groups) == 1:
            return await self._structured(
                prompts.REDUCE_SYSTEM,
                prompts.reduce_user(header, _notes_json(notes)),
                MeetingIntelligenceLLM,
            )
        intermediate: list[dict[str, Any]] = []
        for i, group in enumerate(groups, start=1):
            await self._report(0.8 + 0.1 * i / len(groups), f"Merging notes {i}/{len(groups)}")
            data = await self._structured(
                prompts.CHUNK_SYSTEM,
                prompts.reduce_user(header, _notes_json(group))
                + "\nReturn merged notes for these parts only.",
                ChunkNotesLLM,
            )
            intermediate.append(data.model_dump())
        return await self._reduce(header, intermediate)

    async def _structured(self, system: str, user: str, model: type[Any]) -> Any:
        schema = llm_schema(model)
        last_error: Exception | None = None
        for attempt in range(MAX_SINGLE_PASS_RETRIES + 1):
            try:
                res = await self._provider.generate_structured(
                    system=system, user=user, schema=schema, max_tokens=self._max_output
                )
                self._calls += 1
                self._tokens_in += res.tokens_in
                self._tokens_out += res.tokens_out
                return model.model_validate(res.data)
            except (LLMError, ValidationError) as exc:
                last_error = exc
                log.warning("intelligence.call_failed", attempt=attempt + 1, error=str(exc)[:300])
        raise LLMError(f"LLM output unusable after retries: {last_error}")

    def _finish(self, result: MeetingIntelligenceLLM, *, chunks: int, t0: float) -> SummaryRun:
        return SummaryRun(
            result=result,
            tokens_in=self._tokens_in,
            tokens_out=self._tokens_out,
            calls=self._calls,
            chunks=chunks,
            duration_s=round(time.perf_counter() - t0, 2),
        )

    async def _report(self, pct: float, message: str) -> None:
        if self._progress is not None:
            await self._progress(pct, message)


def _notes_json(notes: list[dict[str, Any]]) -> str:
    return json.dumps(notes, ensure_ascii=False, separators=(",", ":"))


def _group_by_budget(notes: list[dict[str, Any]], budget: int) -> list[list[dict[str, Any]]]:
    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    used = 0
    for note in notes:
        cost = estimate_tokens(_notes_json([note]))
        if current and used + cost > budget:
            groups.append(current)
            current, used = [], 0
        current.append(note)
        used += cost
    if current:
        groups.append(current)
    return groups
