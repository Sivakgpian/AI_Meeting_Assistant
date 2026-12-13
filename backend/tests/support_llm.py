"""A deterministic LLM provider for tests (importable because tests/ is on sys.path through
conftest.py). It speaks the provider protocol exactly, so the summarizer, the stage and the Ask
endpoint run unchanged; only the model is replaced by canned JSON."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from meetmind.intelligence.providers.base import LLMResult

FULL: dict[str, Any] = {
    "suggested_title": "Remote control kickoff",
    "meeting_type": "planning",
    "overview": "Kickoff for the remote control project.",
    "key_points": ["Budget proposal due Friday"],
    "outline": [{"title": "Welcome", "time": "00:00"}, {"title": "Late", "time": "99:00"}],
    "decisions": [
        {
            "text": "Use the blue design",
            "evidence_quote": "We decided to use the blue design for the remote control.",
        }
    ],
    "action_items": [
        {
            "text": "Send the budget proposal",
            "owner": "speaker 2",
            "due": "Friday",
            "evidence_quote": "I will send the budget proposal by Friday.",
        },
        {
            "text": "Invent something",
            "owner": "Nobody",
            "due": None,
            "evidence_quote": "this sentence was never spoken in the meeting at all",
        },
    ],
    "questions": [
        {
            "question": "Review UI mockups next week?",
            "answer": None,
            "asked_by": "Speaker 3",
            "evidence_quote": "Can we also review the user interface mockups next week?",
        }
    ],
    "topics": [{"title": "Design", "summary": "Blue design chosen", "start_time": "00:09"}],
    "keywords": ["budget", "design"],
    "speaker_summaries": [{"speaker": "Speaker 1", "summary": "Ran the meeting."}],
}

NOTES: dict[str, Any] = {
    "summary": "part",
    "key_points": [],
    "decisions": [],
    "action_items": [],
    "questions": [],
    "topics": [],
    "speakers_present": ["Speaker 1"],
}


class ScriptedProvider:
    """Returns canned JSON; records every call so tests can assert the control flow."""

    name = "scripted"
    model = "scripted-1"

    def __init__(
        self,
        replies: list[dict[str, Any]] | None = None,
        *,
        answer: tuple[str, ...] = ("Budget due Friday ", "[00:04]."),
        available: tuple[bool, str] = (True, "scripted"),
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self._replies = list(replies or [])
        self._answer = answer
        self._available = available

    async def check(self) -> tuple[bool, str]:
        return self._available

    async def generate_structured(
        self, *, system: str, user: str, schema: dict[str, Any], max_tokens: int
    ) -> LLMResult:
        self.calls.append({"system": system, "user": user, "schema": schema})
        if self._replies:
            data = self._replies.pop(0)
        else:
            is_notes = "overview" not in schema["properties"]
            data = NOTES if is_notes else FULL
        return LLMResult(data=data, tokens_in=10, tokens_out=5)

    async def stream_text(self, *, system: str, user: str, max_tokens: int) -> AsyncIterator[str]:
        self.calls.append({"system": system, "user": user, "stream": True})
        for piece in self._answer:
            yield piece

    async def aclose(self) -> None:
        return None
