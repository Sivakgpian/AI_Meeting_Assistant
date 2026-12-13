#!/usr/bin/env bash
# Start the MeetMind dev stack in WSL: database, cache, storage, API (:8000) and worker.
# From PowerShell:  wsl -e bash /mnt/d/AI_Meeting_Assistant/infra/scripts/dev-start.sh
# Then, in a Windows terminal:  cd D:\AI_Meeting_Assistant\frontend; npm run dev
set -euo pipefail
cd /mnt/d/AI_Meeting_Assistant
export PATH="$HOME/.local/bin:$PATH"
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/meetmind"
mkdir -p /tmp/meetmind

docker compose --env-file .env -f infra/compose/docker-compose.yml -f infra/compose/compose.dev.yml up -d
cd backend
uv run meetmind migrate >/dev/null

# setsid detaches the processes from this WSL session; without it they can die when the
# `wsl -e bash` call returns, leaving uploads queued forever.
VENV_BIN="$UV_PROJECT_ENVIRONMENT/bin"
if ! pgrep -f "uvicorn meetmind.api.app" >/dev/null; then
  setsid nohup "$VENV_BIN/uvicorn" meetmind.api.app:app --host 0.0.0.0 --port 8000 \
    > /tmp/meetmind/api.log 2>&1 < /dev/null &
fi
if ! pgrep -f "bin/meetmind worker" >/dev/null; then
  setsid nohup "$VENV_BIN/meetmind" worker > /tmp/meetmind/worker.log 2>&1 < /dev/null &
fi
sleep 3
pgrep -f "bin/meetmind worker" >/dev/null && echo "Worker running" || echo "Worker did not start: see /tmp/meetmind/worker.log"

for _ in $(seq 1 30); do curl -sf http://localhost:8000/api/v1/health >/dev/null && break; sleep 1; done
curl -sf http://localhost:8000/api/v1/health >/dev/null && echo "API up on http://localhost:8000" || echo "API did not start: see /tmp/meetmind/api.log"
echo "Worker log: /tmp/meetmind/worker.log"
