"""Ollama through its native API: structured outputs via `format` (a JSON schema), thinking
switched off for summaries, `num_ctx` sized from settings, `keep_alive` between calls."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from meetmind.core.logging import get_logger
from meetmind.core.settings import Settings
from meetmind.intelligence.providers.base import LLMError, LLMResult, parse_json_object

log = get_logger(__name__)


class OllamaProvider:
    name = "ollama"

    def __init__(self, settings: Settings) -> None:
        self.model = settings.llm_model
        self._base_url = settings.llm_base_url.rstrip("/").removesuffix("/v1")
        self._num_ctx = settings.llm_num_ctx
        self._temperature = settings.llm_temperature
        self._keep_alive = settings.llm_keep_alive
        self._thinking = settings.llm_thinking
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(settings.llm_timeout_s, connect=10.0),
        )

    async def check(self) -> tuple[bool, str]:
        try:
            res = await self._client.get("/api/tags", timeout=5.0)
            res.raise_for_status()
        except httpx.HTTPError as exc:
            return False, f"Ollama not reachable at {self._base_url} ({exc.__class__.__name__})"
        names = {m.get("name", "") for m in res.json().get("models", [])}
        wanted = self.model if ":" in self.model else f"{self.model}:latest"
        if wanted not in names and self.model not in names:
            return False, f"model '{self.model}' is not pulled: run `ollama pull {self.model}`"
        return True, f"ollama {self.model} at {self._base_url}"

    def _body(self, system: str, user: str, max_tokens: int) -> dict[str, Any]:
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "options": {
                "num_ctx": self._num_ctx,
                "temperature": self._temperature,
                "num_predict": max_tokens,
            },
            "keep_alive": self._keep_alive,
        }

    async def _chat(self, body: dict[str, Any]) -> dict[str, Any]:
        body = {**body, "think": self._thinking}
        try:
            res = await self._client.post("/api/chat", json=body)
            if res.status_code == 400 and "think" in res.text.lower():
                # Model has no thinking mode at all; the flag is meaningless for it.
                body.pop("think", None)
                res = await self._client.post("/api/chat", json=body)
            res.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise LLMError(
                f"Ollama error {exc.response.status_code}: {exc.response.text[:300]}"
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"Ollama request failed: {exc}") from exc
        return dict(res.json())

    async def generate_structured(
        self, *, system: str, user: str, schema: dict[str, Any], max_tokens: int
    ) -> LLMResult:
        body = self._body(system, user, max_tokens)
        body["stream"] = False
        body["format"] = schema
        data = await self._chat(body)
        text = str(data.get("message", {}).get("content", ""))
        if data.get("done_reason") == "length":
            raise LLMError("Ollama stopped at the output token limit; the JSON is truncated")
        return LLMResult(
            data=parse_json_object(text),
            tokens_in=int(data.get("prompt_eval_count", 0) or 0),
            tokens_out=int(data.get("eval_count", 0) or 0),
            raw_text=text,
            meta={
                "total_duration_s": round((data.get("total_duration") or 0) / 1e9, 2),
                "done_reason": data.get("done_reason"),
            },
        )

    async def stream_text(self, *, system: str, user: str, max_tokens: int) -> AsyncIterator[str]:
        body = self._body(system, user, max_tokens)
        body["stream"] = True
        body["think"] = self._thinking
        try:
            async with self._client.stream("POST", "/api/chat", json=body) as res:
                if res.status_code >= 400:
                    detail = (await res.aread()).decode("utf-8", "replace")[:300]
                    raise LLMError(f"Ollama error {res.status_code}: {detail}")
                async for line in res.aiter_lines():
                    if not line.strip():
                        continue
                    event = json.loads(line)
                    piece = event.get("message", {}).get("content")
                    if piece:
                        yield str(piece)
                    if event.get("done"):
                        return
        except httpx.HTTPError as exc:
            raise LLMError(f"Ollama stream failed: {exc}") from exc

    async def aclose(self) -> None:
        await self._client.aclose()
