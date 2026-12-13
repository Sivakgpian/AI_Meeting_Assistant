"""Provider protocol shared by Ollama, OpenAI-compatible servers and Anthropic."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol


class LLMError(Exception):
    """The provider could not produce a usable answer (network, model, or malformed output)."""


@dataclass(slots=True)
class LLMResult:
    data: dict[str, Any]
    tokens_in: int = 0
    tokens_out: int = 0
    raw_text: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


class LLMProvider(Protocol):
    name: str
    model: str

    async def check(self) -> tuple[bool, str]:
        """Whether the provider is reachable and the model is available (reason otherwise)."""
        ...

    async def generate_structured(
        self, *, system: str, user: str, schema: dict[str, Any], max_tokens: int
    ) -> LLMResult:
        """One call that must return JSON matching `schema` (validated again by the caller)."""
        ...

    def stream_text(self, *, system: str, user: str, max_tokens: int) -> AsyncIterator[str]:
        """Plain-text streaming completion (used by Ask)."""
        ...

    async def aclose(self) -> None: ...


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_json_object(text: str) -> dict[str, Any]:
    """Parse the JSON object in a model reply, tolerating code fences and leading prose."""
    candidate = _FENCE.sub("", text.strip()).strip()
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError:
        start, end = candidate.find("{"), candidate.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise LLMError("Model reply contained no JSON object") from None
        try:
            data = json.loads(candidate[start : end + 1])
        except json.JSONDecodeError as exc:
            raise LLMError(f"Model reply was not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise LLMError("Model reply was JSON but not an object")
    return data
