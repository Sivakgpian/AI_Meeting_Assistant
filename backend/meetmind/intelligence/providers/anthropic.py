"""Anthropic Claude through the official SDK. Structured output uses the stable
`output_config.format = json_schema` feature; Ask streams text."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from meetmind.core.settings import Settings
from meetmind.intelligence.providers.base import LLMError, LLMResult, parse_json_object

DEFAULT_MODEL = "claude-sonnet-5"


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, settings: Settings) -> None:
        from anthropic import AsyncAnthropic

        self.model = settings.llm_model if "claude" in settings.llm_model else DEFAULT_MODEL
        self._api_key = settings.llm_api_key
        self._temperature = settings.llm_temperature
        # The SDK reads ANTHROPIC_BASE_URL for proxies; MM_LLM_BASE_URL is for local servers.
        kwargs: dict[str, Any] = {"timeout": settings.llm_timeout_s, "max_retries": 2}
        if settings.llm_api_key:
            kwargs["api_key"] = settings.llm_api_key
        self._client = AsyncAnthropic(**kwargs)

    async def check(self) -> tuple[bool, str]:
        if not self._api_key:
            return False, "MM_LLM_API_KEY is not set (Anthropic API key)"
        try:
            await self._client.models.retrieve(self.model, timeout=10.0)
        except Exception as exc:  # noqa: BLE001 (SDK raises many types; report, do not crash)
            return False, f"Anthropic API check failed: {exc.__class__.__name__}: {str(exc)[:200]}"
        return True, f"anthropic {self.model}"

    async def generate_structured(
        self, *, system: str, user: str, schema: dict[str, Any], max_tokens: int
    ) -> LLMResult:
        try:
            response = await self._client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"format": {"type": "json_schema", "schema": schema}},
            )
        except Exception as exc:  # noqa: BLE001
            raise LLMError(f"Anthropic request failed: {exc.__class__.__name__}: {exc}") from exc
        text = "".join(
            getattr(block, "text", "") for block in response.content if block.type == "text"
        )
        if response.stop_reason == "max_tokens":
            raise LLMError("Claude stopped at the output token limit; the JSON is truncated")
        return LLMResult(
            data=parse_json_object(text),
            tokens_in=int(response.usage.input_tokens),
            tokens_out=int(response.usage.output_tokens),
            raw_text=text,
            meta={"stop_reason": response.stop_reason},
        )

    async def stream_text(self, *, system: str, user: str, max_tokens: int) -> AsyncIterator[str]:
        try:
            async with self._client.messages.stream(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
            ) as stream:
                async for text in stream.text_stream:
                    yield text
        except Exception as exc:  # noqa: BLE001
            raise LLMError(f"Anthropic stream failed: {exc.__class__.__name__}: {exc}") from exc

    async def aclose(self) -> None:
        await self._client.close()
