# MeetMind backend

FastAPI API, processing worker, and CLI. See `../docs/ARCHITECTURE.md`.

Development (WSL2):

```bash
cd /mnt/d/AI_Meeting_Assistant/backend
export UV_PROJECT_ENVIRONMENT=$HOME/.venvs/meetmind   # keep the venv off the slow /mnt/d mount
uv sync --extra dev
uv run meetmind --help
uv run uvicorn meetmind.api.app:app --reload
```
