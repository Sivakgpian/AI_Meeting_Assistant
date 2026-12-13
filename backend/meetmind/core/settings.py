"""Application settings. Every value comes from the environment (prefix MM_) or a .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def _find_env_file() -> Path | None:
    """Walk up from CWD to find a .env (repo root) so `uv run` works from backend/."""
    for directory in [Path.cwd(), *Path.cwd().parents]:
        candidate = directory / ".env"
        if candidate.is_file():
            return candidate
    return None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MM_",
        env_file=_find_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Core
    env: Literal["development", "test", "production"] = "development"
    secret_key: str = Field(min_length=16)
    allow_registration: bool = False
    base_url: str = "http://localhost:5173"
    # Comma-separated in the environment; NoDecode stops pydantic-settings from JSON-parsing it.
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173"]
    log_level: str = "INFO"
    trust_proxy: bool = False  # honour X-Forwarded-For (only behind Caddy/nginx)
    frontend_dist: str | None = None  # path to built SPA to serve from the API (prod)

    # Auth
    access_token_ttl_s: int = 15 * 60
    refresh_token_ttl_s: int = 30 * 24 * 3600
    invite_ttl_s: int = 7 * 24 * 3600
    cookie_secure: bool | None = None  # None -> derived from env

    # Database / cache
    database_url: str = "postgresql+asyncpg://meetmind:meetmind@localhost:5432/meetmind"
    redis_url: str = "redis://localhost:6379/0"

    # Object storage
    storage_backend: Literal["s3", "local"] = "s3"
    local_storage_root: str = "./data/storage"
    s3_endpoint_url: str = "http://localhost:8333"
    s3_public_endpoint_url: str | None = None  # host the browser uses for presigned URLs
    s3_bucket: str = "meetmind"
    s3_access_key: str = "meetmind"
    s3_secret_key: str = "meetmind-dev-secret"  # noqa: S105 (dev default, overridden in prod)
    s3_region: str = "us-east-1"
    s3_presign_ttl_s: int = 600
    # proxy: stream audio through the API with signed, expiring links (single origin, default).
    # presigned: hand the browser a presigned storage URL (needs a browser-reachable S3 host).
    audio_delivery: Literal["proxy", "presigned"] = "proxy"

    # Uploads
    max_upload_bytes: int = 4 * 1024 * 1024 * 1024
    work_dir: str = "/tmp/meetmind/work"  # noqa: S108 (scratch space for ffmpeg/model IO)

    # Processing
    device: Literal["auto", "cuda", "cpu"] = "auto"
    asr_quantization: str | None = "int8"  # onnx-asr quantization variant (None = fp32)
    worker_poll_s: float = 2.0
    job_lease_s: int = 600
    job_heartbeat_s: int = 30
    gpu_budget_mb: int = 3500
    residency: Literal["per_stage", "resident"] = "per_stage"
    asr_backend: str = "parakeet_onnx"
    asr_model: str = "nemo-parakeet-tdt-0.6b-v3"
    asr_max_chunk_s: int = 60
    asr_overlap_s: int = 5
    asr_batch_size: int = 4
    diar_backend: str = "pyannote_community1"
    hf_token: str | None = Field(default=None, validation_alias="HF_TOKEN")

    # LLM
    llm_provider: Literal["openai_compat", "anthropic"] = "openai_compat"
    llm_base_url: str = "http://localhost:11434/v1"
    llm_model: str = "qwen3.5:4b"
    llm_api_key: str | None = None
    llm_num_ctx: int = 32768
    llm_thinking: bool = False

    # Capture
    attendee_url: str | None = None
    attendee_api_key: str | None = None
    attendee_webhook_secret: str | None = None
    bot_display_name: str = "MeetMind Notetaker (recording)"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def cookies_secure(self) -> bool:
        return self.cookie_secure if self.cookie_secure is not None else self.is_production


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
