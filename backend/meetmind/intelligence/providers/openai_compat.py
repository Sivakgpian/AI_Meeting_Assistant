"""Any OpenAI-compatible chat-completions server: OpenAI itself, vLLM, Ollama's compat layer,
and hosted ones that use a non-"/v1" path for the same shape (Gemini's is
"/v1beta/openai", with no further "/v1" segment). Structured output through
`response_format=json_schema`, falling back to `json_object` plus the schema in the prompt when
the server rejects the strict form."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlsplit

import httpx

from meetmind.core.settings import Settings
from meetmind.intelligence.providers.base import LLMError, LLMResult, parse_json_object


class OpenAICompatProvider:
    name = "openai_compat"

    def __init__(self, settings: Settings) -> None:
        self.model = settings.llm_model
        base = settings.llm_base_url.rstrip("/")
        # A bare host (just "http://host:port", the common OpenAI/vLLM/Ollama shorthand) gets the
        # conventional "/v1" appended. A base URL that already has its own path (Gemini's
        # OpenAI-compatible endpoint is "https://generativelanguage.googleapis.com/v1beta/openai",
        # which is already fully versioned and must not get a second "/v1") is used exactly as
        # given, so `MM_LLM_BASE_URL` is always "whatever precedes /chat/completions".
        self._base_url = base if urlsplit(base).path not in ("", "/") else base + "/v1"
        self._temperature = settings.llm_temperature
        headers = {}
        if settings.llm_api_key:
            headers["Authorization"] = f"Bearer {settings.llm_api_key}"
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers=headers,
            timeout=httpx.Timeout(settings.llm_timeout_s, connect=10.0),
        )

    async def check(self) -> tuple[bool, str]:
        try:
            res = await self._client.get("/models", timeout=5.0)
            res.raise_for_status()
        except httpx.HTTPError as exc:
            return False, f"LLM server not reachable at {self._base_url} ({exc.__class__.__name__})"
        # Gemini lists ids as "models/<name>"; OpenAI, vLLM and Ollama list the bare name.
        ids = {str(m.get("id", "")).rsplit("/", 1)[-1] for m in res.json().get("data", [])}
        if ids and self.model not in ids:
            return False, f"model '{self.model}' is not served (available: {len(ids)} models)"
        return True, f"openai-compatible {self.model} at {self._base_url}"

    def _messages(self, system: str, user: str) -> list[dict[str, str]]:
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    async def _post(self, body: dict[str, Any]) -> httpx.Response:
        try:
            return await self._client.post("/chat/completions", json=body)
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM request failed: {exc}") from exc

    async def generate_structured(
        self, *, system: str, user: str, schema: dict[str, Any], max_tokens: int
    ) -> LLMResult:
        base = {
            "model": self.model,
            "messages": self._messages(system, user),
            "temperature": self._temperature,
            "max_tokens": max_tokens,
        }
        strict = {
            **base,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "meetmind_output", "schema": schema, "strict": True},
            },
        }
        res = await self._post(strict)
        if res.status_code == 400:
            fallback = {
                **base,
                "messages": self._messages(
                    system
                    + "\nReply with a single JSON object matching this JSON schema:\n"
                    + json.dumps(schema),
                    user,
                ),
                "response_format": {"type": "json_object"},
            }
            res = await self._post(fallback)
        if res.status_code >= 400:
            raise LLMError(f"LLM error {res.status_code}: {res.text[:300]}")
        data = res.json()
        choice = (data.get("choices") or [{}])[0]
        text = str((choice.get("message") or {}).get("content") or "")
        if choice.get("finish_reason") == "length":
            raise LLMError("The model stopped at the output token limit; the JSON is truncated")
        usage = data.get("usage") or {}
        return LLMResult(
            data=parse_json_object(text),
            tokens_in=int(usage.get("prompt_tokens", 0) or 0),
            tokens_out=int(usage.get("completion_tokens", 0) or 0),
            raw_text=text,
        )

    async def stream_text(self, *, system: str, user: str, max_tokens: int) -> AsyncIterator[str]:
        body = {
            "model": self.model,
            "messages": self._messages(system, user),
            "temperature": self._temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        try:
            async with self._client.stream("POST", "/chat/completions", json=body) as res:
                if res.status_code >= 400:
                    detail = (await res.aread()).decode("utf-8", "replace")[:300]
                    raise LLMError(f"LLM error {res.status_code}: {detail}")
                async for line in res.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        return
                    event = json.loads(payload)
                    delta = ((event.get("choices") or [{}])[0].get("delta") or {}).get("content")
                    if delta:
                        yield str(delta)
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM stream failed: {exc}") from exc

    async def aclose(self) -> None:
        await self._client.aclose()
