"""Application settings. Every value comes from the environment (prefix MM_) or a .env file."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# D:\AI_Meeting_Assistant\vendor in a checkout (meetmind/core/settings.py -> repo root).
REPO_VENDOR_DIR = Path(__file__).resolve().parents[3] / "vendor"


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

    # Model weights (ASR, VAD, diarization) are cached here instead of ~/.cache, so every
    # downloaded model lives in one place: <models_dir>/huggingface and <models_dir>/torch.
    # Empty -> <repo>/vendor. Explicit HF_HOME / TORCH_HOME environment variables still win.
    models_dir: str | None = None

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

    # LLM (Phase 3). ollama: native API (structured outputs via `format`, thinking off);
    # openai_compat: vLLM / OpenAI / any /v1/chat/completions server; anthropic: Claude API.
    llm_provider: Literal["ollama", "openai_compat", "anthropic"] = "ollama"
    llm_base_url: str = "http://localhost:11434"
    llm_model: str = "qwen3.5:4b"
    llm_api_key: str | None = None
    llm_num_ctx: int = 32768  # context window the summarizer may fill (prompt + output)
    llm_max_output_tokens: int = 4096
    llm_temperature: float = 0.2
    llm_timeout_s: float = 900.0  # CPU inference of a long meeting chunk can take minutes
    llm_keep_alive: str = "10m"  # Ollama only: keep the model loaded between calls
    llm_thinking: bool = False  # reasoning modes add hallucination on summaries (D-010)
    llm_enabled: bool = True  # False skips the intelligence stage entirely

    # Capture
    attendee_url: str | None = None
    attendee_api_key: str | None = None
    attendee_webhook_secret: str | None = None
    bot_display_name: str = "MeetMind Notetaker (recording)"
    # Public URL Attendee should POST bot events to (bot-level webhook), e.g.
    # https://meetmind.example.com/api/v1/capture/attendee/webhook. Empty -> rely on a
    # project-level webhook configured in Attendee, or on polling (capture_sync_interval_s).
    attendee_webhook_url: str | None = None
    # Rewrites the scheme/host of Attendee's presigned recording URL (keeping the signed Host
    # header) when the storage host Attendee signs for is not resolvable from MeetMind.
    attendee_download_base_url: str | None = None
    attendee_delete_after_fetch: bool = True  # remove Attendee's copy once MeetMind stored it
    attendee_timeout_s: float = 30.0
    capture_sync_interval_s: int = 60  # worker polls active bots (webhook fallback); 0 = off

    # Speaker identification (Phase 6). Cosine similarity of a meeting cluster centroid to a
    # profile centroid must reach the threshold and beat the next-best profile by the margin.
    # Defaults come from `meetmind speakers calibrate` (docs/BENCHMARKS.md).
    speaker_identification_enabled: bool = True
    speaker_match_threshold: float = 0.55
    speaker_match_margin: float = 0.10
    # Match first against the meeting's own team (fewer people to confuse a voice with, so the
    # margin rule rejects fewer true matches), then fall back to the rest of the organization for
    # any speaker still unidentified (covers guests from other teams). No-op for a meeting with
    # no team, or once an org is small enough that it makes no difference.
    speaker_scope_to_team: bool = True
    speaker_profile_retention_days: int = 365
    speaker_learn_from_confirmations: bool = True
    # Never learn a voice far from the profile: above the highest different-speaker score of the
    # calibration run (0.288), below in-session same-speaker scores (>= 0.77).
    speaker_learn_min_score: float = 0.35
    speaker_max_confirmed_samples: int = 20
    speaker_max_enrollment_samples: int = 5
    speaker_centroid_retention_days: int = 90  # unmatched meeting centroids are purged after this
    speaker_enroll_timeout_s: int = 300

    # Enterprise (Phase 7)
    metrics_token: str | None = None  # bearer token required by GET /metrics when set
    oidc_google_client_id: str | None = None
    oidc_google_client_secret: str | None = None
    oidc_microsoft_client_id: str | None = None
    oidc_microsoft_client_secret: str | None = None
    # "organizations" = any work/school tenant (email must be verified by the tenant: xms_edov);
    # a tenant GUID restricts sign-in to that directory (recommended).
    oidc_microsoft_tenant: str = "organizations"
    oidc_auto_provision: bool = False  # create unknown users on first OIDC sign-in
    oidc_allowed_domains: Annotated[list[str], NoDecode] = []  # empty = any domain
    calendar_sync_interval_s: int = 300
    calendar_lookahead_h: int = 24
    calendar_join_window_s: int = 120  # auto-join when an event starts within this window
    calendar_max_ics_bytes: int = 5 * 1024 * 1024
    calendar_allow_private_urls: bool = False  # allow ICS URLs on private/loopback addresses
    worker_maintenance: bool = True  # retention (daily) + calendar sync loops in the worker

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("oidc_allowed_domains", mode="before")
    @classmethod
    def _split_domains(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip().lower().lstrip("@") for item in value.split(",") if item.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def cookies_secure(self) -> bool:
        return self.cookie_secure if self.cookie_secure is not None else self.is_production

    @property
    def models_path(self) -> Path:
        return Path(self.models_dir) if self.models_dir else REPO_VENDOR_DIR


def apply_model_cache_env(settings: Settings) -> None:
    """Point the Hugging Face and torch caches at `models_path`. Model libraries are imported
    lazily (inside backend `load()`), after settings exist, so they pick these paths up."""
    root = settings.models_path
    os.environ.setdefault("HF_HOME", str(root / "huggingface"))
    os.environ.setdefault("TORCH_HOME", str(root / "torch"))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()  # type: ignore[call-arg]
    apply_model_cache_env(settings)
    return settings
