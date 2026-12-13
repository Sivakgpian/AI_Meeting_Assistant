from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from meetmind.api.schemas.common import ORMModel
from meetmind.db.models import MeetingSource, Platform, Visibility


class MeetingCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    team_id: str | None = None
    visibility: Visibility = Visibility.team
    platform: Platform = Platform.upload
    starts_at: datetime | None = None
    consent_notice: str | None = Field(default=None, max_length=2000)


class MeetingUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    team_id: str | None = None
    visibility: Visibility | None = None
    platform: Platform | None = None
    starts_at: datetime | None = None


class RecordingOut(ORMModel):
    id: str
    kind: str
    original_filename: str | None
    mime: str | None
    size_bytes: int | None
    duration_s: float | None
    sample_rate: int | None
    channels: int | None
    channel_index: int | None
    channel_map: dict[str, Any]
    created_at: datetime


class JobStageOut(ORMModel):
    stage: str
    status: str
    started_at: datetime | None
    finished_at: datetime | None
    metrics: dict[str, Any]
    error: str | None


class JobOut(ORMModel):
    id: str
    meeting_id: str
    kind: str
    start_stage: str
    status: str
    attempt: int
    max_attempts: int
    progress: int
    current_stage: str | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    stages: list[JobStageOut] = []


class MeetingOut(ORMModel):
    id: str
    title: str
    team_id: str | None
    team_name: str | None = None
    owner_user_id: str | None
    owner_name: str | None = None
    starts_at: datetime
    ends_at: datetime | None
    duration_s: float | None
    platform: str
    source: str
    visibility: str
    status: str
    language: str
    error: str | None
    created_at: datetime
    updated_at: datetime
    latest_job: JobOut | None = None


class MeetingDetailOut(MeetingOut):
    recordings: list[RecordingOut] = []
    current_version_id: str | None = None
    consent_notice: str | None = None


class MeetingListOut(BaseModel):
    items: list[MeetingOut]
    next_cursor: str | None = None
    total: int


class AudioUrlOut(BaseModel):
    url: str
    expires_in: int
    mime: str | None
    kind: str


class WordOut(BaseModel):
    i: int
    s: float
    e: float
    t: str
    c: float | None = None
    ch: int | None = None


class SegmentOut(ORMModel):
    id: str
    idx: int
    start_s: float
    end_s: float
    text: str
    speaker_key: str | None
    speaker_id: str | None = None  # resolved after merges
    channel: int | None
    has_overlap: bool
    confidence: float | None
    words: list[WordOut] = []


class SpeakerOut(ORMModel):
    id: str
    key: str
    display_name: str
    user_id: str | None
    user_name: str | None = None
    source: str
    confidence: float | None
    color_index: int
    order_index: int
    merged_into_id: str | None
    talk_time_s: float
    word_count: int
    segment_count: int
    share: float = 0.0  # fraction of all talk time (resolved speakers only)


class SpeakerUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    user_id: str | None = None
    clear_user: bool = False


class SpeakerMerge(BaseModel):
    into_id: str


class TranscriptVersionOut(ORMModel):
    id: str
    kind: str
    parent_id: str | None
    is_current: bool
    asr_backend: str | None
    asr_model: str | None
    config: dict[str, Any]
    stats: dict[str, Any]
    created_by_user_id: str | None
    note: str | None
    created_at: datetime


class TranscriptOut(BaseModel):
    version: TranscriptVersionOut
    segments: list[SegmentOut]
    speakers: list[SpeakerOut] = []


class SegmentEdit(BaseModel):
    text: str = Field(min_length=0, max_length=10000)


class ReprocessRequest(BaseModel):
    from_stage: str = "preprocess"


class UploadResult(BaseModel):
    meeting: MeetingOut
    job: JobOut


class WorkerSystemOut(BaseModel):
    gpu: dict[str, Any]
    device: str
    device_reason: str
    asr_backend: str
    asr_model: str
    diarization_backend: str = ""
    diarization_configured: bool = False
    diarization_reason: str = ""
    queue_depth: int
    running: int
    source: str = Field(description="Where the info came from", default="api-process")


class MeetingSourceOut(BaseModel):
    source: MeetingSource
