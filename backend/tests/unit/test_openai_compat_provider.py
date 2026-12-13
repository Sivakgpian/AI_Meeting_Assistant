"""Base-URL construction for the OpenAI-compatible provider: a bare host gets the conventional
`/v1` appended, but a host that already carries its own path (Gemini's OpenAI-compatible
endpoint, `https://generativelanguage.googleapis.com/v1beta/openai`, has no further `/v1`
segment) is used exactly as given."""

from __future__ import annotations

import httpx
import pytest

from meetmind.core.settings import Settings
from meetmind.intelligence.providers.openai_compat import OpenAICompatProvider


def _settings(base_url: str) -> Settings:
    return Settings(secret_key="x" * 32, llm_base_url=base_url)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("http://localhost:11434", "http://localhost:11434/v1"),  # bare host (Ollama compat)
        ("https://api.openai.com", "https://api.openai.com/v1"),  # bare host (OpenAI)
        ("https://api.openai.com/", "https://api.openai.com/v1"),  # trailing slash
        ("http://vllm-host:8000/v1", "http://vllm-host:8000/v1"),  # already versioned, unchanged
        (
            "https://generativelanguage.googleapis.com/v1beta/openai",
            "https://generativelanguage.googleapis.com/v1beta/openai",
        ),  # Gemini: already fully versioned, must not gain a second /v1
        (
            "https://generativelanguage.googleapis.com/v1beta/openai/",
            "https://generativelanguage.googleapis.com/v1beta/openai",
        ),
    ],
)
async def test_base_url_gets_v1_only_when_the_host_is_bare(given: str, expected: str) -> None:
    provider = OpenAICompatProvider(_settings(given))
    try:
        assert provider._base_url == expected
    finally:
        await provider.aclose()


@pytest.mark.parametrize(
    ("served_ids", "model", "ok"),
    [
        (["models/gemini-3.8-flash", "models/gemini-3.5-flash-lite"], "gemini-3.8-flash", True),
        (["gpt-5-mini", "qwen3.5:2b"], "qwen3.5:2b", True),  # bare ids (OpenAI/vLLM/Ollama)
        (["models/gemini-3.8-flash"], "gemini-9-ultra", False),
        ([], "anything", True),  # servers that list nothing are trusted
    ],
)
async def test_check_accepts_gemini_prefixed_model_ids(
    served_ids: list[str], model: str, ok: bool
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/models")
        return httpx.Response(200, json={"data": [{"id": i} for i in served_ids]})

    settings = Settings(  # type: ignore[call-arg]
        secret_key="x" * 32,
        llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        llm_model=model,
    )
    provider = OpenAICompatProvider(settings)
    provider._client = httpx.AsyncClient(
        base_url=provider._base_url, transport=httpx.MockTransport(handler)
    )
    try:
        result, reason = await provider.check()
        assert result is ok, reason
    finally:
        await provider.aclose()
