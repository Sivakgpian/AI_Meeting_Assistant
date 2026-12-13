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

# --- Production (Phase 7, see docs/DEPLOYMENT.md) ----------------------------------------
# CPU-only server (no NVIDIA GPU): make prod-up COMPOSE_OVERRIDES="-f infra/compose/compose.cpu.yml"
COMPOSE_PROD := docker compose --env-file .env -f infra/compose/compose.prod.yml $(COMPOSE_OVERRIDES)
PROFILES ?=

.PHONY: prod-config prod-build prod-up prod-down prod-logs prod-ps prod-migrate backup

prod-config:   ## validate the production compose file against .env
	$(COMPOSE_PROD) --profile monitoring config --quiet && echo "compose.prod.yml OK"
prod-build:
	$(COMPOSE_PROD) build
prod-up:       ## build, migrate and start the production stack (PROFILES="--profile monitoring")
	infra/scripts/seaweedfs-config.sh
	$(COMPOSE_PROD) $(PROFILES) up -d --build
prod-down:
	$(COMPOSE_PROD) --profile monitoring down
prod-logs:
	$(COMPOSE_PROD) $(PROFILES) logs -f --tail=200
prod-ps:
	$(COMPOSE_PROD) --profile monitoring ps
prod-migrate:
	$(COMPOSE_PROD) run --rm migrate
backup:        ## database dump + bucket mirror into /var/backups/meetmind (BACKUP_DIR=...)
	infra/scripts/backup.sh $(BACKUP_DIR)