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
- [x] Verified on real data (2026-12-13, CPU only, RTX 3050 unusable until the driver update): AMI ES2002a first 8 min -> 4 speakers found (the meeting has 4 participants; the introductions "I'm David / Andrew / Greg" each land on their own cluster), 55 turns, 10 overlap words, 0 unknown words. Timings on CPU: ASR 83 s, diarization 1627 s (about 3.4x real time; the WeSpeaker embedding pass dominates), alignment 0.8 s. Diarization needs the GPU for daily use; the pipeline is correct but slow without it
- [x] Preprocess: "one speaker per channel" requested on a single-channel file now falls back to mixed mode (diarization runs) and records `per_speaker_ignored`; CLI `meetmind reprocess <meeting> --from <stage>`
- [x] Tests: alignment unit tests, diarization end-to-end on a real AMI excerpt (`tests/fixtures/ami_es2002a_4spk_60s.flac`, CC BY 4.0; on 60 s pyannote keeps 2-3 of the 4 voices apart, the test checks marketing vs. manager, then rename, assign, filter, merge, cycle rejection, unmerge, reprocess-from-align reuse)
- [x] Adversarial code review of Phase 2 (2026-12-13; 6 reviewers, 2 independent verifiers per finding, run against the code) and fixes: alignment scans bounded by prefix-max segment ends (nested overlap segments were missed), smoothing only overrides weakly assigned words between close neighbours, nearest-gap tie-break prefers the previous segment, hard turn ceiling at 2x `max_duration_s`, `_make_exclusive` keeps the tail of an enclosing segment, pyannote progress hook follows the real 4.2 step order, GPU cache reclaimed after a failed stage; runner: skipped stages no longer overshoot 100 %, retries reuse completed stages by output provenance (D-016), lease ownership checked before terminal writes and `LeaseLostError` (D-017), storage I/O off the event loop, gated-model/token errors skip diarization instead of failing the job, ordered progress relay; align refreshes default names/colours on re-run and refuses to label a version that changed underneath it; API: edits/restores refused while a job runs, whitespace-only names rejected, merge/unmerge lock speaker rows (no concurrent cycles), single bulk word re-pointing UPDATE, `speaker_label` fallback for versions aligned under an older run; frontend: undo-merge reachable from the target speaker's menu, chip click no longer filters and opens the menu at once, rename draft resynced, active word recomputed when the filter changes, no refetch storm on first load, stable row memoisation, correct empty state. Unit tests: 72 passed
- [ ] Speaker-count hints from upload form (`num_speakers`) and from bot participants (Phase 5)

## Phase 3: Meeting intelligence

- [x] Providers behind one protocol (`intelligence/providers`): `ollama` (native API: JSON-schema `format`, thinking off, `num_ctx`, `keep_alive`), `openai_compat` (vLLM/OpenAI, `response_format` json_schema with json_object fallback), `anthropic` (SDK, `output_config.format` structured outputs). `check()` probes reachability and model presence; `/jobs/system` reports it
- [x] Schemas: LLM-facing models without constraint keywords (strict-mode friendly), stored payload with verified evidence (`quote`, `start_s`, `end_s`, `verified`, `score`), meeting type, outline/topic times parsed from the `[mm:ss]` line prefixes
- [x] Map-reduce summariser sized from `MM_LLM_NUM_CTX`: single pass when the transcript fits, else per-part notes merged (hierarchically if needed); one retry on invalid JSON; token and call counts stored per run
- [x] Evidence verifier: every quote is fuzzy-aligned (rapidfuzz, threshold 82) against the spoken text and mapped back to a time span; misses are kept but flagged `unverified` and counted
- [x] Prompt-injection guard (D-018): transcript inside `<transcript>` as data, delimiter-lookalikes neutralised, rules in the system prompt, no tools, schema validation, evidence verification
- [x] Stage `intelligence` (after align, before index; skipped with a reason when the LLM is disabled, unreachable, the model is not pulled, or the transcript is empty); regeneration = reprocess from `intelligence` (earlier stages reused by provenance)
- [x] Migration 0004: `meeting_intelligence` (versioned payload + provider/model/prompt version/tokens/verification counts, `is_current`) and `action_items` (status open/done/dismissed, owner as spoken + matched speaker + user, due text/date, evidence, verified); regeneration carries status/owner/due over to restated items (fuzzy text match >= 90)
- [x] API: `GET /meetings/{id}/intelligence`, `POST .../intelligence/regenerate` (202 job), `GET/PATCH .../action-items`, `GET /action-items` across visible meetings (status, mine, team), `POST /meetings/{id}/ask` (SSE: token events, then citations parsed from `[mm:ss]` and bounded by the meeting duration); audit entries for regenerate, item updates, asks
- [x] Frontend: Notes / Action items / Decisions & Q&A / Topics / Speakers / Ask tabs on the meeting page with seek-on-click evidence and citations, regenerate, "use as title"; `/action-items` page and dashboard card for the user's open items; LLM status in the admin system page
- [x] Tests: 15 unit tests (rendering/chunking, index, evidence, excerpt selection, citations, strict schema, map-reduce control flow and retry, payload verification, speaker matching) and an integration test with a scripted provider (stage, endpoints, carry-over, 409 while a job is queued, SSE stream, unreachable LLM -> skipped)
- [x] Dev setup decision (2026-12-13): Ollama runs on the Windows host (outside the 5 GB WSL cap) with `qwen3.5:2b`; production default stays `qwen3.5:4b` or larger. See README "LLM for meeting notes"
- [ ] Real-model run on the AMI sample once Ollama is installed on this PC (quality check of notes/action items with qwen3.5:2b; expect minutes per meeting on CPU)
- [ ] Cross-meeting action-item view by owner with due-date reminders (Phase 7 with email)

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
