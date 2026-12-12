# MeetMind developer commands (run inside WSL2).
COMPOSE := docker compose --env-file .env -f infra/compose/docker-compose.yml
COMPOSE_DEV := $(COMPOSE) -f infra/compose/compose.dev.yml
export UV_PROJECT_ENVIRONMENT ?= $(HOME)/.venvs/meetmind

.PHONY: up down logs ps sync api worker migrate test lint fmt frontend

up:            ## start core services with dev port mappings
	$(COMPOSE_DEV) up -d
down:
	$(COMPOSE_DEV) down
logs:
	$(COMPOSE_DEV) logs -f --tail=100
ps:
	$(COMPOSE_DEV) ps

sync:          ## install backend deps into $(UV_PROJECT_ENVIRONMENT)
	cd backend && uv sync --extra dev
api:           ## run the API with reload
	cd backend && uv run uvicorn meetmind.api.app:app --reload --host 0.0.0.0 --port 8000
worker:
	cd backend && uv run meetmind worker
migrate:
	cd backend && uv run alembic upgrade head
test:
	cd backend && uv run pytest -q
lint:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy meetmind
fmt:
	cd backend && uv run ruff format . && uv run ruff check --fix .
frontend:      ## Vite dev server (Node on Windows or WSL)
	cd frontend && pnpm dev
