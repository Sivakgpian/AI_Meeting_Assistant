# MeetMind architecture

This document is the source of truth for structure and for every major engineering decision.
Decisions are appended to the log at the bottom with alternatives and trade-offs; they are never
silently changed.

## 1. System overview

```
                 +----------------------+        +-----------------------+
  Browser  <---> |  api (FastAPI)       | <----> |  postgres (pgvector)  |
  (Vite SPA)     |  REST + WebSocket    |        |  data, FTS, job queue |
                 +----------+-----------+        +-----------+-----------+
                            | enqueue / progress              ^
                            v                                 |
                 +----------------------+        +-----------+-----------+
                 |  redis               |        |  worker               |
                 |  progress pub/sub,   | <----> |  one job at a time    |
                 |  rate limits         |        |  stage-by-stage models|
                 +----------------------+        +-----------+-----------+
                                                             |
   +-----------------+   +---------------------+   +---------v-----------+
   | attendee (bot)  |-->| storage (S3 compat) |<--| ffmpeg, VAD, ASR,   |
   | Phase 5 sidecar |   | recordings, derived |   | diarization, LLM    |
   +-----------------+   +---------------------+   +---------------------+
```

- **api**: FastAPI app (`meetmind.api`). Serves `/api/v1`, WebSocket progress, webhooks, and the built SPA in production.
- **worker**: `meetmind.worker` runs the processing pipeline; same image as the API, `MM_DEVICE` selects CUDA or CPU.
- **postgres**: all structured data, full-text search, pgvector (speaker embeddings in Phase 6), and the job queue.
- **redis**: pub/sub for progress events and rate limiting only. It is never the source of truth.
- **storage**: S3-compatible bucket for original recordings, derived audio, peaks, exports. Private; the browser receives short-lived presigned URLs.
- **ollama**: local LLM for meeting intelligence (Phase 3). CPU-only in development.
- **attendee**: unmodified bot engine run as a sidecar (Phase 5).

## 2. Backend module map (`backend/meetmind`)

| Module | Responsibility |
|---|---|
| `core` | settings (env prefix `MM_`), structured logging, ULID ids, Fernet crypto, domain errors, Redis client |
| `db` | SQLAlchemy base, async session, ORM models (one file per aggregate) |
| `auth` | password hashing, JWT access tokens, refresh rotation, invites, RBAC dependencies, rate limiting |
| `audit` | append-only audit log writer |
| `api` | FastAPI app factory, routers, schemas, serializers |
| `audio` (Phase 1) | ffmpeg probing/extraction/normalization, waveform peaks, VAD, chunking, timestamp reconciliation |
| `asr` (Phase 1) | `ASRBackend` protocol and backends (`parakeet_onnx`, `cohere_transcribe`, `parakeet_nemo`) |
| `diarization` (Phase 2) | `DiarizationBackend` and the pyannote backend |
| `alignment` (Phase 2) | word-to-speaker assignment, turns, overlap flags (pure functions) |
| `speakers` (Phase 2/6) | speaker naming, merge, assignment; later embeddings and matching |
| `glossary` (Phase 3) | custom vocabulary and correction versions |
| `intelligence` (Phase 3) | `LLMProvider`, schemas, prompts, map-reduce, evidence verification |
| `search`, `export` (Phase 4) | Postgres FTS; TXT/JSON/SRT/VTT/DOCX/PDF renderers |
| `pipeline`, `jobs` (Phase 1) | stage registry, model residency, Postgres-backed queue, worker loop |
| `ingestion` (Phase 1/5) | `CaptureAdapter` protocol; upload, browser recorder, Attendee |
| `cli` | `meetmind` Typer commands |

## 3. Security model (Phase 0)

- Passwords: Argon2id. Minimum 10 characters with mixed case or digits.
- Sessions: 15-minute HS256 JWT access tokens carried as `Authorization: Bearer`; opaque refresh tokens stored hashed (SHA-256) in `refresh_tokens`, delivered as an `httpOnly; SameSite=Strict` cookie scoped to `/api/v1/auth`, rotated on every use. Reuse of a rotated token revokes all sessions of that user (theft detection).
- CSRF: refresh and logout require the `X-Requested-With: MeetMind` header, which browsers never send cross-site without CORS approval.
- Registration: closed after first-run setup (`MM_ALLOW_REGISTRATION=false`); accounts are created from invite links (7-day expiry, single use, hashed at rest).
- RBAC: `is_org_admin` on users; `team_memberships.role` in {team_admin, member}. Org admins pass every team check.
- Rate limits: Redis fixed window per IP on setup, login, register, invite accept. Fails open with an error log if Redis is unavailable so a cache outage cannot lock everyone out.
- Audit: `audit_log` rows for setup, login success/failure, password changes, user changes, team and membership changes, invites. Org admins can read them.
- Secrets at rest: `core.crypto.encrypt_text` (Fernet derived from `MM_SECRET_KEY`) for stored credentials from Phase 5/7.

## 4. Data model (Phase 0)

`organizations` 1-n `users` (unique email per org); `users` 1-n `auth_identities` (OIDC link, unused until Phase 7); `users` 1-n `refresh_tokens`; `organizations` 1-n `teams`; `team_memberships` (user, team, role); `invites` (org, email, hashed token, optional team + role, admin flag); `audit_log`.

Later phases add their own tables in their own migrations (see `docs/DEVELOPMENT_PLAN.md`).

## 5. Decision log

### D-001 Monorepo with separate backend and frontend toolchains
Alternatives: separate repos; single Python app serving templates. Chosen: one repo, `backend/` (uv) and `frontend/` (Vite). Trade-off: two toolchains, but one PR per feature and one version.

### D-002 PostgreSQL as the job queue (not Celery/RQ/Dramatiq)
Alternatives: Celery + Redis (prefork workers clash with CUDA, visibility timeouts on 30-minute jobs), RQ/Dramatiq (fork semantics vs resident models), arq. Chosen: a `jobs` table leased with `SELECT ... FOR UPDATE SKIP LOCKED`, heartbeats, and retries. Trade-off: no ecosystem of queue dashboards, but one source of truth, durable, and visible in the product UI. Volume is 4-10 jobs/day.

### D-003 ONNX Runtime Parakeet as the default ASR
Alternatives: NeMo Parakeet (phrase boosting, but heavy CUDA/torch pins), Cohere Transcribe 2.0 Nano (best small-model benchmarks, no custom vocabulary, released 2026-12-07), Whisper (hallucinates on silence without VAD, slower). Chosen: `parakeet_onnx` via onnx-asr for Phases 1-7; Cohere and NeMo as switchable backends benchmarked in Phase 8 on the company's own recordings. Trade-off: no decoder-level vocabulary boosting until the NeMo backend is enabled; glossary corrections are applied as a separate transcript version instead.

### D-004 Immutable transcript versions
Alternatives: mutate segments in place with a `text_corrected` column. Chosen: `transcript_versions` rows of kind `asr_raw | glossary_corrected | llm_corrected | user_edited` with parent links and model/config snapshots. Trade-off: more rows, but verbatim ASR output is never lost and every correction is attributable.

### D-005 Preserve original audio and channels
Chosen: store the original object untouched, extract per-channel WAVs before any downmix, then derive mono 16 kHz for VAD/diarization. Per-channel sources (one speaker per channel) skip diarization.

### D-006 Stage-by-stage model residency on small GPUs
Chosen: `ResidencyPolicy.per_stage` by default (load, run, unload); `resident` only when benchmarks on the production card justify it. GPU memory is sampled per stage and stored on `job_stages`.

### D-007 Vite + React SPA instead of Next.js
Alternatives: Next.js App Router. Chosen: Vite SPA served as static files by the API container. Trade-off: no SSR, which this authenticated app does not need; simpler image and faster dev server on WSL2.

### D-008 SeaweedFS for object storage in Compose
Alternatives: plain filesystem volume (no presigned URLs, and Attendee requires S3), MinIO (community edition in maintenance), Garage (AGPL). Chosen: SeaweedFS (Apache-2.0) behind a generic S3 client so any S3 endpoint works.

### D-009 Attendee as an unmodified capture sidecar
Alternatives: Vexa (Apache-2.0, Zoom web-client only), building our own Playwright bots, native platform recording APIs only. Chosen: Attendee (ELv2, free for internal use) after a standalone proof of concept per platform; native API adapters later. Trade-off: a Django+Celery sidecar and platform accounts the company must provision.

### D-010 Local LLM through Ollama with a provider abstraction
Alternatives: vLLM (reserves GPU memory up front, awkward on a shared card), cloud APIs only. Chosen: Ollama (CPU in dev, GPU on prod) behind `LLMProvider` with OpenAI-compatible and Anthropic adapters. No LiteLLM dependency (compromised releases in 2026).

### D-011 Diarization before speaker identification
Chosen: anonymous speaker clusters with rename/merge/assign ship in Phase 2; voiceprint enrollment (consent-gated, deletable, retention-limited) only in Phase 6 after diarization is reliable on real recordings.

### D-013 Speaker identities as pointers, cluster keys immutable (Phase 2)
Alternatives: rewrite `speaker_key` on segments when users rename or merge speakers. Chosen: segments keep the diarizer's cluster key forever; `meeting_speakers` holds display name, assigned user and a `merged_into_id` pointer; the API resolves merges on read. Trade-off: one extra join per transcript read, but renames/merges are instant, reversible, auditable, and transcript versions stay immutable. A diarization re-run may relabel clusters, in which case user names are kept only for keys that still exist.

### D-014 Missing credentials skip a stage instead of failing the job (Phase 2)
Chosen: stages raise `StageSkipped(reason)` for configuration gaps (no HF token, per-speaker channels); the runner records the stage as skipped with the reason and later stages adapt (no speakers, but a complete transcript). Admins see the reason in the stage timeline and in `/jobs/system`.

### D-015 Audio streamed through the API with signed links (Phase 1 fix)
Alternatives: presigned object-storage URLs (SeaweedFS rejected the signatures; also requires exposing the storage host to browsers). Chosen: `/meetings/{id}/audio/stream` with an HMAC-signed, expiring link and HTTP Range support; presigned URLs remain available via `MM_AUDIO_DELIVERY=presigned` for deployments with a browser-reachable S3 host.

### D-016 Stage reuse is decided by output provenance, not by stage index (Phase 2 review)
Alternatives: keep "reuse everything before the start stage" and re-run every stage on an automatic retry. Chosen: before a job starts, the runner captures the newest `done` (or `skipped`+`reused`) stage row per stage across all jobs of the meeting, with the config hash of the run that produced the output. A stage is reused only when its outputs exist and that hash equals the current one; a retry (attempt > 1) may reuse any such output, an explicit reprocess from stage N only outputs of its own earlier attempt for stages >= N. Trade-off: one extra query per job; in return a retry after a diarization failure no longer re-runs ASR and never produces duplicate `asr_raw` versions, and a model or setting change forces a re-run instead of silently reusing stale output.

### D-017 Lease ownership gates every terminal write; blocking I/O stays off the event loop (Phase 2 review)
Chosen: `run_job` receives the worker id, heartbeats with it, and raises `LeaseLostError` when the heartbeat fails; failure and cancel handlers re-check `owns_lease` after refreshing the job and return without writing when another worker holds it. All storage calls (download, upload, delete, exists) run through `asyncio.to_thread` so a multi-GB download cannot stall the heartbeat task and expire the lease. Progress from the pyannote thread is relayed through a single consumer coroutine (ordered, failures logged). Trade-off: a lost lease ends the attempt silently on this worker; the reclaiming worker reports the job's fate.

### D-018 Meeting intelligence: grounded, verified, provider-agnostic (Phase 3)
Alternatives: one long prompt returning free text; an agent with retrieval tools; LangChain/LiteLLM-style frameworks. Chosen: a small provider protocol (`generate_structured`, `stream_text`, `check`) with three adapters (Ollama native, OpenAI-compatible, Anthropic) and JSON-schema structured output everywhere; a map-reduce summariser sized from the configured context window; every quote the model attributes to the transcript is fuzzy-aligned against the spoken text and either mapped to a time span or flagged unverified; action items are stored as rows (status, owner, due) and carried over across regenerations by text similarity so user edits survive; Ask answers from lexically selected excerpts and cites `[mm:ss]` times that are validated against the meeting. The transcript is always passed as delimited data with the rules in the system prompt, the model gets no tools, and outputs are schema-validated, which is the prompt-injection defence described in SECURITY.md. Trade-offs: a small local model produces plainer notes than a hosted one (the adapter switch is one setting); lexical excerpt selection for Ask is replaced by full-text search in Phase 4; thinking modes stay off because they add hallucination on summaries.

### D-012 Invite links instead of outbound email (Phase 0)
Alternatives: SMTP integration from day one. Chosen: the API returns the invite link once to the inviter, who shares it. SMTP delivery is an optional Phase 7 addition. Trade-off: one manual step, no mail infrastructure required to start.
