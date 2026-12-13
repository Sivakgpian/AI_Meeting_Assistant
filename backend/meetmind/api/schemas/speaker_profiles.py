"""Voice profile API schemas. Vectors are never part of any response."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class ConsentText(BaseModel):
    version: str
    text: str


class SpeakerProfileOut(BaseModel):
    id: str
    status: str
    consent_given_at: datetime | None
    consent_version: str | None
    consent_current: bool
    retention_until: datetime | None
    sample_count: int
    enrollment_samples: int
    confirmed_samples: int
    embedding_model: str | None
    created_at: datetime
    updated_at: datetime


class MySpeakerProfile(BaseModel):
    profile: SpeakerProfileOut | None
    consent: ConsentText
    retention_days: int
    min_sample_s: float
    max_sample_s: float
    learn_from_confirmations: bool
    identification_enabled: bool


class ConsentIn(BaseModel):
    consent_text_version: str = Field(min_length=1, max_length=40)


class EnrollResult(BaseModel):
    profile: SpeakerProfileOut
    speech_s: float
    duration_s: float


class AdminSpeakerProfileOut(SpeakerProfileOut):
    user_id: str
    user_name: str
    user_email: str
    user_active: bool
