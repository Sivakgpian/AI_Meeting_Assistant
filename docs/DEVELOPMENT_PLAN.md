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

- [ ] SeaweedFS storage service + `S3Storage` (boto3, presigned GET)
- [ ] Meetings, recordings, transcript_versions, segments, words, jobs, job_stages (migration 0002)
- [ ] Streamed, resumable upload endpoint
- [ ] Postgres-backed job queue (SKIP LOCKED lease, heartbeat, retries) + worker loop
- [ ] Stages: preprocess (original + per-channel + mono + peaks), vad (Silero), asr (`parakeet_onnx` with VAD-bounded chunks + overlap reconciliation), index
- [ ] GPU memory sampling per stage; CPU fallback
- [ ] WebSocket progress
- [ ] Meeting page: waveform player, synced transcript, version selector, inline edit (`user_edited` version), reprocess
- [ ] Tests: chunk packing/reconciliation, leasing, upload-to-transcript integration, CPU pipeline fixture
- [!] GPU acceleration in dev waits on the NVIDIA driver update (529.04 -> 580+)

## Phase 2: Diarization

- [ ] pyannote community-1 backend (HF token check), alignment, turns, overlap flags
- [ ] meeting_speakers; rename, merge, assign participant, speaker filter, talk-time analytics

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
