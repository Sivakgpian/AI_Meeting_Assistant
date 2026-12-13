"""Phase 7 request/response models: API keys, share links, retention, usage, OIDC, calendar."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from meetmind.api.schemas.common import ORMModel

# --- API keys ---------------------------------------------------------------------------------


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scope: Literal["read", "write"] = "read"
    expires_in_days: int | None = Field(default=90, ge=1, le=730)  # None = never expires


class ApiKeyOut(ORMModel):
    id: str
    name: str
    prefix: str
    scope: str
    last_used_at: datetime | None
    last_used_ip: str | None
    expires_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime
    active: bool = True


class ApiKeyCreated(ApiKeyOut):
    key: str  # the secret, shown once


# --- Share links ------------------------------------------------------------------------------


class ShareLinkCreate(BaseModel):
    expires_in_days: int = Field(ge=1, le=30)
    include_transcript: bool = True
    include_notes: bool = True
    include_audio: bool = False


class ShareLinkOut(ORMModel):
    id: str
    meeting_id: str
    expires_at: datetime
    include_transcript: bool
    include_notes: bool
    include_audio: bool
    revoked_at: datetime | None
    view_count: int
    last_viewed_at: datetime | None
    created_at: datetime
    created_by_name: str | None = None
    active: bool = True


class ShareLinkCreated(ShareLinkOut):
    url: str  # contains the token, shown once
    token: str


class SharedSegment(BaseModel):
    start_s: float
    end_s: float
    text: str
    speaker: str | None


class SharedSpeaker(BaseModel):
    key: str
    name: str
    color_index: int


class SharedActionItem(BaseModel):
    text: str
    owner: str | None
    due: str | None
    status: str
    start_s: float | None


class SharedAudio(BaseModel):
    url: str
    mime: str | None
    expires_in: int


class SharedMeetingOut(BaseModel):
    title: str
    starts_at: datetime
    duration_s: float | None
    platform: str
    org_name: str
    expires_at: datetime
    include_transcript: bool
    include_notes: bool
    include_audio: bool
    notes: dict[str, Any] | None = None
    action_items: list[SharedActionItem] = []
    segments: list[SharedSegment] = []
    speakers: list[SharedSpeaker] = []
    audio: SharedAudio | None = None
    peaks: dict[str, Any] | None = None


# --- Retention --------------------------------------------------------------------------------


class RetentionSettings(BaseModel):
    retention_days: int | None = Field(default=None, ge=1, le=36500)  # None = keep forever


class RetentionOut(RetentionSettings):
    meetings_affected_now: int = 0  # meetings that the next run would delete
    last_run_at: datetime | None = None


class RetentionRunOut(BaseModel):
    meetings_deleted: int
    objects_deleted: int
    share_links_purged: int
    api_keys_purged: int
    speaker_profiles_purged: int | None
    errors: list[str] = []


# --- Usage ------------------------------------------------------------------------------------


class UsageMonth(BaseModel):
    month: str  # YYYY-MM
    team_id: str | None
    team_name: str
    audio_hours: float
    meetings: int


class StageTiming(BaseModel):
    stage: str
    runs: int
    avg_s: float
    max_s: float


class UsageOut(BaseModel):
    from_: datetime = Field(serialization_alias="from")
    to: datetime
    months: list[UsageMonth]
    meetings_created: int
    jobs_total: int
    jobs_by_status: dict[str, int]
    failure_rate: float  # failed / (succeeded + failed)
    stage_timings: list[StageTiming]
    llm_tokens_in: int
    llm_tokens_out: int
    llm_runs: int
    storage_bytes: int
    queue_depth: int
    running: int


# --- OIDC -------------------------------------------------------------------------------------


class AuthProviderOut(BaseModel):
    id: str  # google | microsoft
    name: str
    start_url: str


class OidcExchange(BaseModel):
    code: str = Field(min_length=10, max_length=200)


# --- Calendar ---------------------------------------------------------------------------------


class CalendarConnectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    ics_url: str = Field(min_length=10, max_length=2000)
    auto_join: bool = False
    default_team_id: str | None = None


class CalendarConnectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    auto_join: bool | None = None
    default_team_id: str | None = None


class CalendarConnectionOut(ORMModel):
    id: str
    kind: str
    name: str
    url_host: str
    auto_join: bool
    default_team_id: str | None
    last_synced_at: datetime | None
    error: str | None
    created_at: datetime
    upcoming_count: int = 0


class CalendarEventOut(ORMModel):
    id: str
    connection_id: str
    title: str
    starts_at: datetime
    ends_at: datetime
    meeting_url: str | None
    platform: str | None
    bot_session_id: str | None
    meeting_id: str | None
    status: str
    error: str | None


class CalendarSyncOut(BaseModel):
    connection: CalendarConnectionOut
    events_found: int
    with_meeting_link: int
