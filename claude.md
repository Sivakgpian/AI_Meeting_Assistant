# MeetMind

Self-hosted AI meeting assistant (Fireflies.ai replacement). A product used daily by real teams,
not a demo: correctness, privacy and reliability beat cleverness.

## How to work

1. **Think before coding.** State assumptions. If a request is ambiguous, ask. If a simpler
   approach exists, say so. Surface trade-offs instead of picking silently.
2. **Simplicity first.** Write the minimum code that solves the problem. No speculative
   features, abstractions, config knobs or "future-proofing". If 200 lines could be 50, rewrite.
3. **Surgical changes.** Touch only what the task needs. Match the existing style. Don't refactor,
   reformat or "improve" adjacent code. Remove only the dead code your change created.
4. **Goal-driven.** Turn the task into a verifiable goal (a failing test, a reproduced bug), make
   it pass, then check lint, types and tests. Loop until it is verified, then stop.

## Product rules

- Never claim something works without running it. Unverified integrations are labelled
  "unverified" in docs and reports. Never claim a quality target without a benchmark number.
- No mocks or placeholders in product code. Tests may stub third-party HTTP only.
- Every endpoint is org-scoped (`meetings/access.py`, `auth/deps.py`); sensitive actions write
  an audit entry; secrets are encrypted at rest and never logged; transcripts are untrusted
  input to the LLM.
- Original audio and ASR output are immutable. Corrections and edits create new transcript
  versions. Speaker merges are pointers, never rewrites.
- A missing credential or dependency skips a pipeline stage with a reason; it never fails a job.
- Schema changes only through a new Alembic migration. Never edit an applied migration.
- Voice profiles are biometric data: explicit consent, retention limit, deletion on request.

## Stack and layout

- `backend/` Python 3.12, FastAPI, SQLAlchemy 2 async, Alembic, Postgres 17 (also the job queue),
  Redis, S3 storage. Pipeline stages in `meetmind/pipeline/stages/`, one file per stage.
- `frontend/` Vite + React 19 + TypeScript + Tailwind 4 + TanStack Query.
- `infra/` Docker Compose, scripts. `docs/` ARCHITECTURE (decision log), DEVELOPMENT_PLAN,
  SECURITY, PRIVACY, CAPTURE, DEPLOYMENT, BENCHMARKS. Update the plan and decision log with every
  change of substance.
- `vendor/` all downloaded model weights (git-ignored). Never cache models anywhere else.

## Commands (backend and git run in WSL2; Node runs on Windows)

```bash
cd backend && uv run ruff check . && uv run mypy meetmind   # lint + types
cd backend && uv run pytest -m "not models" -q              # fast suite (CI)
cd backend && uv run pytest -q                              # full suite, loads models (slow on CPU)
cd backend && uv run meetmind migrate | worker | reprocess <meeting> --from <stage>
cd frontend && npm run build && npm run lint
```

- Virtualenv: `UV_PROJECT_ENVIRONMENT=~/.venvs/meetmind`. From PowerShell, run WSL commands
  through a script file; inline bash quoting breaks.
- Dev GPU is a 4 GB RTX 3050: load one model at a time, unload after each stage, CPU fallback.

## Git

- Work on `dev` only. Never push to `main`. Never commit `.env`, recordings or `vendor/` content.
