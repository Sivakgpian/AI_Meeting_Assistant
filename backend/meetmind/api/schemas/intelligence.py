from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field, field_validator

from meetmind.api.schemas.common import ORMModel
from meetmind.db.models import ActionItemStatus
from meetmind.intelligence.schemas import MeetingIntelligencePayload


class ActionItemOut(ORMModel):
    id: str
    meeting_id: str
    idx: int
    text: str
    owner_name: str | None
    owner_speaker_id: str | None
    owner_user_id: str | None
    owner_user_name: str | None = None
    due_text: str | None
    due_date: date | None
    status: str
    evidence_quote: str | None
    evidence_start_s: float | None
    evidence_end_s: float | None
    verified: bool
    created_at: datetime
    updated_at: datetime
    meeting_title: str | None = None
    meeting_starts_at: datetime | None = None


class ActionItemUpdate(BaseModel):
    status: ActionItemStatus | None = None
    text: str | None = Field(default=None, max_length=2000)
    owner_user_id: str | None = None
    clear_owner: bool = False
    due_date: date | None = None
    clear_due: bool = False

    @field_validator("text")
    @classmethod
    def _clean_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned


class IntelligenceOut(ORMModel):
    id: str
    meeting_id: str
    version_id: str | None
    is_current: bool
    status: str
    provider: str
    model: str
    prompt_version: str
    tokens_in: int
    tokens_out: int
    llm_calls: int
    chunks: int
    duration_s: float
    verified_count: int
    unverified_count: int
    error: str | None
    created_at: datetime
    payload: MeetingIntelligencePayload
    action_items: list[ActionItemOut] = []


class ActionItemListOut(BaseModel):
    items: list[ActionItemOut]
    total: int


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)

    @field_validator("question")
    @classmethod
    def _clean_question(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 3:
            raise ValueError("question is too short")
        return cleaned
