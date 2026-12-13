"""Base-URL construction for the OpenAI-compatible provider: a bare host gets the conventional
`/v1` appended, but a host that already carries its own path (Gemini's OpenAI-compatible
endpoint, `https://generativelanguage.googleapis.com/v1beta/openai`, has no further `/v1`
segment) is used exactly as given."""

from __future__ import annotations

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
