"""LLM provider adapters. `create_provider(settings)` is the only entry point the rest of the
code uses, so tests can swap in a scripted provider and deployments can switch by config."""

from __future__ import annotations

from meetmind.core.settings import Settings
from meetmind.intelligence.providers.base import LLMError, LLMProvider, LLMResult


def create_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "ollama":
        from meetmind.intelligence.providers.ollama import OllamaProvider

        return OllamaProvider(settings)
    if settings.llm_provider == "openai_compat":
        from meetmind.intelligence.providers.openai_compat import OpenAICompatProvider

        return OpenAICompatProvider(settings)
    if settings.llm_provider == "anthropic":
        from meetmind.intelligence.providers.anthropic import AnthropicProvider

        return AnthropicProvider(settings)
    raise ValueError(f"Unknown LLM provider '{settings.llm_provider}'")


__all__ = ["LLMError", "LLMProvider", "LLMResult", "create_provider"]
