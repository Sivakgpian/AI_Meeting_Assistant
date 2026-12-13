from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from meetmind.api.schemas.common import ORMModel
from meetmind.db.models import Visibility


class CaptureBotCreate(BaseModel):
    meeting_url: str = Field(min_length=8, max_length=4000)
    title: str | None = Field(default=None, max_length=300)
    team_id: str | None = None
    visibility: Visibility = Visibility.team
    join_at: datetime | None = None

    @field_validator("meeting_url")
    @classmethod
    def _strip_url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ParticipantOut(ORMModel):
    id: str
    display_name: str
    platform_participant_id: str
    is_host: bool
    joined_at: datetime | None
    left_at: datetime | None
    speech_events: int


class BotMeetingOut(BaseModel):
    id: str
    title: str
    status: str
    platform: str
    team_id: str | None
    starts_at: datetime
    error: str | None


class BotSessionOut(ORMModel):
    id: str
    meeting_id: str
    provider: str
    external_id: str | None
    meeting_url: str
    normalized_url: str
    platform: str
    status: str
    provider_state: str | None
    is_active: bool
    join_at: datetime | None
    bot_name: str
    error: str | None
    recording_fetched_at: datetime | None
    ended_at: datetime | None
    created_by_user_id: str | None
    created_at: datetime
    updated_at: datetime
    meeting: BotMeetingOut | None = None
    participants: list[ParticipantOut] = []


class BotSessionListOut(BaseModel):
    items: list[BotSessionOut]


class CaptureStatusOut(BaseModel):
    provider: str = "attendee"
    configured: bool
    reason: str | None
    webhook_configured: bool
    webhook_reason: str | None
    webhook_url: str | None
    bot_display_name: str
    sync_interval_s: int


class WebhookAck(BaseModel):
    ok: bool = True
    duplicate: bool = False
