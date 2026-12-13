# MeetMind

Self-hosted AI meeting assistant: records meetings (bot, browser recorder, or upload), transcribes
them with an open-weight speech model on your own GPU, separates and names speakers, and produces
evidence-backed summaries, decisions, and action items. Built to replace Fireflies.ai for internal
daily meetings with no per-seat fees and no audio leaving your infrastructure.

Status: **Phase 0 (foundation) complete; Phase 1 (upload-to-transcript) in progress.** See
`docs/DEVELOPMENT_PLAN.md` for the live checklist and `docs/ARCHITECTURE.md` for design decisions.

## Stack

- Backend: Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic, PostgreSQL 17 (+pgvector), Redis
- Processing: ONNX Runtime (NVIDIA Parakeet TDT via onnx-asr), Silero VAD, pyannote diarization, Ollama LLM
- Frontend: Vite, React 19, TypeScript, Tailwind 4, Radix primitives, TanStack Query
- Storage: any S3-compatible store (SeaweedFS in Compose)
- Capture: Attendee bot engine as an unmodified sidecar (Phase 5)
- Deployment: Docker Compose (Linux + NVIDIA Container Toolkit); development through WSL2 on Windows

## Quick start (development, WSL2 Ubuntu)

1. One-time system setup (Docker Engine, Compose, ffmpeg, Node, NVIDIA Container Toolkit), as root:

   ```powershell
   wsl -u root -e bash /mnt/d/AI_Meeting_Assistant/infra/scripts/wsl-setup.sh
   ```

   Then open a new WSL shell so the `docker` group applies. Install `uv` for your user if missing:
   `curl -LsSf https://astral.sh/uv/install.sh | sh`.

2. Configure and start infrastructure:

   ```bash
   cd /mnt/d/AI_Meeting_Assistant
   cp .env.example .env            # set MM_SECRET_KEY (openssl rand -hex 32)
   make up                         # postgres, redis, object storage
   make sync                       # backend venv at ~/.venvs/meetmind
   make migrate
   make api                        # http://localhost:8000/api/docs
   ```

3. Frontend (Node 24, from Windows or WSL):

   ```bash
   cd frontend && npm install && npm run dev   # http://localhost:5173 (proxies /api to :8000)
   ```

4. Open http://localhost:5173 and complete the one-time setup page (organization + first admin).
   Public registration is off by default; invite people from **People & invites**.

5. LLM for meeting notes (Phase 3). The worker summarises each meeting with a local model through
   Ollama; without a reachable model the pipeline still produces the transcript and marks the
   notes stage as skipped. On a Windows dev PC run Ollama on the host (outside the WSL memory
   cap), once, from an elevated PowerShell:

   ```powershell
   powershell -ExecutionPolicy Bypass -File infra\scripts\windows-ollama-setup.ps1   # installs, opens port 11434 to WSL, pulls qwen3.5:2b
   ```

   Put the printed gateway address into `.env` (`MM_LLM_BASE_URL=http://<gateway>:11434`,
   `MM_LLM_MODEL=qwen3.5:2b`) and restart the worker. On a Linux server use the `ollama`
   container or service with `MM_LLM_BASE_URL=http://ollama:11434` and a larger model
   (`qwen3.5:4b` or more). Switch to a hosted model with `MM_LLM_PROVIDER=anthropic` plus
   `MM_LLM_API_KEY`, or any OpenAI-compatible server with `MM_LLM_PROVIDER=openai_compat`.

   For quick testing without installing anything, Google's Gemini API has a free tier and speaks
   the OpenAI-compatible shape:

   ```env
   MM_LLM_PROVIDER=openai_compat
   MM_LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
   MM_LLM_MODEL=gemini-3.8-flash
   MM_LLM_API_KEY=<key from https://aistudio.google.com/apikey>
   ```

   `gemini-3.8-flash` is the current free-of-charge flash model (check
   <https://ai.google.dev/gemini-api/docs/pricing> for what is free today, model names and tiers
   change); `gemini-3.5-flash-lite` is a lighter, faster, also-free alternative. The free tier is
   rate-limited (check <https://ai.google.dev/gemini-api/docs/rate-limits> for current numbers),
   fine for trying the feature on one meeting at a time but not for production volume. Google
   states that free-tier content is used to improve their models, so do not point this at the
   free tier for meetings with sensitive content; a paid key or a local model keep data private.

## Glossary and benchmarks

Add product names, acronyms and their usual misrecognitions on the **Glossary** page (org admins
for the whole organisation, team admins for their team). Every new or reprocessed meeting gets a
`glossary_corrected` transcript version; the verbatim ASR version stays in the version history.

```bash
cd backend
uv run meetmind glossary export-nemo -o phrases.txt   # NeMo phrase-boosting file
uv run meetmind bench list                           # benchmark datasets (AMI ES2002a)
uv run meetmind bench run --dataset ami-es2002a-8min  # WER/CER, timestamps, terms -> benchmarks/reports/
```

Measured results and the comparison with the plan targets are in `docs/BENCHMARKS.md`.

## Tests

```bash
make test        # backend unit + integration (integration needs Docker for testcontainers)
make lint        # ruff + mypy
cd frontend && npm run typecheck && npm run lint && npm test
```

## Repository layout

```
backend/     FastAPI API, worker, CLI (package `meetmind`), Alembic migrations, tests
frontend/    Vite + React SPA
infra/       Docker Compose, Dockerfiles, setup scripts, Attendee sidecar config
docs/        Architecture decision log, development plan, deployment, models, security, privacy
benchmarks/  Evaluation datasets (manifests) and reports (Phase 8)
```

## License and third-party components

MeetMind itself is proprietary to the operating company. Bundled and downloaded components keep
their own licenses (Parakeet CC-BY-4.0, pyannote community-1 CC-BY-4.0, Silero MIT, Qwen Apache-2.0,
Attendee ELv2, SeaweedFS Apache-2.0). See `docs/MODELS.md` once models are integrated.
