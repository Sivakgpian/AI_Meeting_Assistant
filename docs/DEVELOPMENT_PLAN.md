# MeetMind development plan

Status legend: [x] done and verified, [~] in progress, [ ] pending, [!] blocked (reason noted).
Updated: 2026-12-12.

## Phase 0: Foundation

- [x] Repository scaffold (monorepo: backend uv project, frontend Vite app, infra compose, docs)
- [x] Backend settings (MM_* env), structlog logging, ULID ids, Fernet crypto, domain errors
- [x] Database models: organizations, users, auth_identities, refresh_tokens, invites, teams, team_memberships, audit_log
- [x] Alembic migration 0001 (hand-written, includes `CREATE EXTENSION vector`)
- [x] Auth: argon2id passwords, 15-min JWT access tokens, rotating httpOnly refresh cookie with reuse detection, anti-CSRF header, Redis rate limiting (fail-open with error log)
- [x] First-run setup endpoint; public registration disabled by default; invite links (returned to the inviter, no SMTP yet)
- [x] RBAC: org admin, team admin, member; dependencies `OrgAdmin`, `TeamAdmin`, `TeamMember`
- [x] API routers: health, auth, users, teams, invites, audit
- [x] CLI: `meetmind migrate`, `meetmind setup-admin`, `meetmind api`
- [x] Unit tests (auth primitives); integration tests written (testcontainers Postgres + Redis)
- [x] Frontend: design tokens (light/dark), UI primitives, API client with silent refresh, auth store, theme store
- [x] Frontend pages: setup, login, invite accept, app shell, dashboard, teams, team detail, admin people/invites, audit log, settings (typecheck, lint, build pass)
- [x] CI workflow (lint, mypy, unit + integration with service containers, frontend typecheck/lint/test/build)
- [x] Docs: README, ARCHITECTURE decision log (D-001..D-012), SECURITY, PRIVACY
- [x] Production API image (`infra/docker/Dockerfile.api`, multi-stage with SPA) and `api` compose service (profile `app`)
- [x] Unit tests pass (10), ruff + mypy clean, committed as 498d57f
- [x] Docker Engine, Compose, ffmpeg, Node, NVIDIA Container Toolkit installed in WSL2 (user ran `infra/scripts/wsl-setup.sh`)
- [x] Compose core stack up (postgres healthy, redis healthy, SeaweedFS bucket created, presigned URL roundtrip OK); migration 0001 applied
- [x] Integration tests pass against real Postgres + Redis (testcontainers); full suite 23 passed; fixes: NoDecode for comma-separated env lists, per-test engine/redis reset, removed deprecated ORJSONResponse
- [x] API readiness verified at `/api/v1/health/ready`; Vite dev server proxies `/api` to the WSL API
- [ ] Browser walkthrough by the user: `/setup` -> create team -> invite -> accept in a private window
- [!] GPU inside containers needs the NVIDIA Windows driver >= 570 (currently 529.04): `nvidia-container-cli: requirement error: unsatisfied condition: cuda>=12.8`. CPU path unaffected.

## Phase 1: Upload-to-transcript (first major milestone)

- [x] Storage abstraction: `S3Storage` (boto3, multipart streaming, presigned GET, prefix delete) + `LocalStorage` for tests; SeaweedFS bucket in compose
- [x] Migration 0002: meetings, recordings, transcript_versions, transcript_segments, transcript_words, jobs, job_stages
- [x] Streamed upload endpoint (`POST /uploads`, 4 GB limit, type allow-list, per-speaker-channel flag). Resumable chunked upload deferred to the browser recorder (Phase 5)
- [x] Postgres-backed job queue (`FOR UPDATE SKIP LOCKED`, 10-min lease, 30 s heartbeat, backoff retries, cooperative cancel) + worker loop + `meetmind worker` CLI
- [x] Stages: preprocess (original kept, per-channel WAVs before any downmix, mono 16 kHz, waveform peaks), vad (Silero via onnx-asr, CPU), asr (`parakeet_onnx`, VAD-bounded chunks with 5 s overlap + reconciliation, subword->word timestamps with confidence), index
- [x] Immutable transcript versions: `asr_raw` from the worker, `user_edited` from segment edits, restore any version as current
- [x] GPU memory sampling per stage (nvidia-smi), device resolution with CPU fallback, `meetmind system-info`
- [x] WebSocket progress (`/api/v1/ws`, Redis pub/sub, snapshot on subscribe), job progress persisted
- [x] API: meetings list (filters, cursor), detail, patch, delete (purges storage), audio presigned URL (audited), peaks, transcript, versions, restore, segment edit, reprocess; jobs list/get/cancel/retry/system
- [x] Frontend: meetings list with filters, upload page with drag-drop + progress, meeting page with canvas waveform player (click-to-seek, speed, J/L/Space), word-synced transcript (only the active row re-renders), find-in-transcript, follow-playback toggle, version history + restore, inline edit, stage timeline with live progress, reprocess menu, edit details, delete; dashboard shows recent meetings
- [x] Tests: chunk planning/reconciliation (8), tokens->words + segmenter (4), end-to-end pipeline on a LibriSpeech clip (upload -> worker -> transcript -> reprocess with stage reuse -> edit -> restore -> delete). Full suite: 28 passed. CI runs `-m "not models"`
- [ ] Manual check with a real 30-60 min company meeting recording (quality + timing on CPU)
- [!] GPU acceleration in dev waits on the NVIDIA driver update (529.04 -> 580+); `uv sync --extra gpu` afterwards installs onnxruntime-gpu

## Phase 2: Diarization

- [x] Dependencies: `cpu` / `gpu` extras (torch from the PyTorch index, pyannote.audio 4.2); torchcodec cannot load against FFmpeg 8 so audio is fed to pyannote as in-memory waveforms
- [x] `DiarizationBackend` protocol + pyannote community-1 backend (HF token check with actionable error, exclusive + overlapping outputs, progress hook, CPU/CUDA)
- [x] Stage `diarize` (stores `diarization.json` as a recording artifact; skipped with reason when HF_TOKEN missing or in per-speaker-channel mode) and stage `align` (max-overlap word assignment, isolated-flip smoothing, overlap flags, turn building, in-place re-segmentation keeping word rows immutable)
- [x] Runner supports `StageSkipped` (status skipped + reason) so a missing credential never fails a job
- [x] Migration 0003 `meeting_speakers`: immutable cluster `key`, display name, user assignment, colour, order, talk time/words/segments, `merged_into_id` pointer (merges are reversible and never rewrite transcript rows)
- [x] API: `GET/PATCH /meetings/{id}/speakers/{sid}` (rename, assign person), `merge`, `unmerge`; transcript returns resolved `speaker_id` per segment, `speakers` with talk-time share, `?speaker=` filter; `/jobs/system` reports diarization configuration
- [x] Frontend: speaker chips with colours on turn changes, rename inline, assign to a person, merge/undo, speaker filter (click a chip), Speakers panel with talk-time bars and shares, overlap badges, skipped-stage reasons in the timeline
- [x] Tests: alignment unit tests (5), diarization end-to-end on a synthetic two-speaker clip (rename, assign, filter, merge, cycle rejection, unmerge, reprocess-from-align reuse). Suite: 35 passed, 1 skipped (needs HF_TOKEN)
- [ ] Run the diarization test and the AMI sample once a valid `HF_TOKEN` is in `.env` (the current line is still the empty template)
- [ ] Speaker-count hints from upload form (`num_speakers`) and from bot participants (Phase 5)

## Phase 3: Meeting intelligence

- [ ] LLM providers (Ollama/OpenAI-compatible, Anthropic), schemas, map-reduce, evidence verifier
- [ ] Summary, key points, decisions, action items, topics, Q&A, per-speaker summaries, Ask

## Phase 4: Search and exports

- [ ] Postgres FTS with filters; archive list; TXT/JSON/SRT/VTT/DOCX/PDF

## Phase 5: Meeting capture

- [ ] Attendee pinned compose profile + standalone PoC (guest joins, then signed-in Meet/Teams)
- [ ] AttendeeAdapter, capture UI, browser recorder with consent banner, docs/CAPTURE.md

## Phase 6: Speaker identification

- [ ] Consent flow, enrollment, WeSpeaker/TitaNet embeddings, pgvector matching, retention, deletion

## Phase 7: Enterprise

- [ ] Calendar auto-join, OIDC, API keys, share links, retention jobs, usage monitoring, Caddy, monitoring, prod compose

## Phase 8: Benchmarks and optimization

- [ ] Harness, datasets, ASR/diarization comparisons, GPU size table, final defaults, BENCHMARKS.md
