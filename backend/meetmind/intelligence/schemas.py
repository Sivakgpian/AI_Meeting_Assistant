"""Pydantic models for what the LLM must return (`*LLM`) and for the verified payload stored
in `meeting_intelligence.payload` and served by the API.

LLM-facing models avoid constraint keywords (min/max length, patterns): Anthropic's structured
outputs reject them and llama.cpp grammars ignore them. Every field is required so strict JSON
modes accept the schema; optional values are `str | None`."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

MeetingType = Literal[
    "standup",
    "planning",
    "review",
    "decision",
    "one_on_one",
    "interview",
    "training",
    "customer",
    "other",
]


class _LLMModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ActionItemLLM(_LLMModel):
    text: str
    owner: str | None
    due: str | None
    evidence_quote: str


class DecisionLLM(_LLMModel):
    text: str
    evidence_quote: str


class QuestionLLM(_LLMModel):
    question: str
    answer: str | None
    asked_by: str | None
    evidence_quote: str


class TopicLLM(_LLMModel):
    title: str
    summary: str
    start_time: str  # mm:ss as printed at the start of transcript lines


class OutlineLLM(_LLMModel):
    title: str
    time: str  # mm:ss


class SpeakerSummaryLLM(_LLMModel):
    speaker: str
    summary: str


class MeetingIntelligenceLLM(_LLMModel):
    suggested_title: str
    meeting_type: MeetingType
    overview: str
    key_points: list[str]
    outline: list[OutlineLLM]
    decisions: list[DecisionLLM]
    action_items: list[ActionItemLLM]
    questions: list[QuestionLLM]
    topics: list[TopicLLM]
    keywords: list[str]
    speaker_summaries: list[SpeakerSummaryLLM]


class ChunkNotesLLM(_LLMModel):
    """Per-chunk extraction for long meetings (map step)."""

    summary: str
    key_points: list[str]
    decisions: list[DecisionLLM]
    action_items: list[ActionItemLLM]
    questions: list[QuestionLLM]
    topics: list[TopicLLM]
    speakers_present: list[str]


def llm_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON schema in the shape strict providers accept: no titles/defaults, objects closed."""
    schema = model.model_json_schema()
    _tidy(schema)
    return schema


def _tidy(node: Any) -> None:
    """Strip schema metadata in place. `properties` and `$defs` are name maps, so their keys
    (which may legitimately be "title" or "default") are never touched, only their values."""
    if isinstance(node, dict):
        node.pop("title", None)
        node.pop("default", None)
        if node.get("type") == "object" and "properties" in node:
            node["additionalProperties"] = False
            node["required"] = list(node["properties"].keys())
        for key, value in node.items():
            if key in ("properties", "$defs") and isinstance(value, dict):
                for child in value.values():
                    _tidy(child)
            else:
                _tidy(value)
    elif isinstance(node, list):
        for item in node:
            _tidy(item)


# --- Stored / served payload -----------------------------------------------------------------


class Evidence(BaseModel):
    quote: str
    start_s: float | None = None
    end_s: float | None = None
    verified: bool = False
    score: float | None = None


class ActionItemPayload(BaseModel):
    text: str
    owner: str | None = None
    due: str | None = None
    evidence: Evidence


class DecisionPayload(BaseModel):
    text: str
    evidence: Evidence


class QuestionPayload(BaseModel):
    question: str
    answer: str | None = None
    asked_by: str | None = None
    evidence: Evidence


class TopicPayload(BaseModel):
    title: str
    summary: str
    start_s: float | None = None


class OutlinePayload(BaseModel):
    title: str
    start_s: float | None = None


class SpeakerSummaryPayload(BaseModel):
    speaker: str
    speaker_id: str | None = None
    summary: str


class VerificationStats(BaseModel):
    verified: int = 0
    unverified: int = 0


class MeetingIntelligencePayload(BaseModel):
    suggested_title: str
    meeting_type: str
    overview: str
    key_points: list[str]
    outline: list[OutlinePayload]
    decisions: list[DecisionPayload]
    action_items: list[ActionItemPayload]
    questions: list[QuestionPayload]
    topics: list[TopicPayload]
    keywords: list[str]
    speaker_summaries: list[SpeakerSummaryPayload]
    verification: VerificationStats = VerificationStats()
