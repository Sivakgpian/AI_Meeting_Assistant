# Deploying MeetMind

One Ubuntu server with an NVIDIA GPU runs the whole stack with Docker Compose:
Caddy (HTTPS) -> API (FastAPI + the built web app) -> Postgres, Redis, SeaweedFS (S3), Ollama,
and the GPU worker. Files: `infra/compose/compose.prod.yml`, `infra/caddy/Caddyfile`,
`infra/docker/Dockerfile.api`, `infra/docker/Dockerfile.worker`, `infra/monitoring/`,
`infra/scripts/backup.sh`.

Status: the compose file, Caddyfile and Prometheus config are validated (`docker compose config`,
`caddy validate`, `promtool`); the images were not built or run on a production server yet.

## 1. Server

| | Minimum | Recommended |
|---|---|---|
| OS | Ubuntu 24.04 LTS (22.04 works) | 24.04 LTS |
| CPU / RAM | 8 cores / 32 GB | 16 cores / 64 GB |
| GPU | NVIDIA, 8 GB VRAM, driver >= 570 (CUDA 12.8) | 16-24 GB VRAM (ASR + diarization + a 7-8B LLM side by side) |
| Disk | 200 GB SSD | 1 TB SSD; recordings are about 30-60 MB per hour (MP3/Opus) plus 115 MB/h of derived 16 kHz WAV |
| Network | ports 80 and 443 reachable from the internet (Let's Encrypt), a DNS name | same, plus outbound HTTPS for model downloads, OIDC and calendars |

Sizing notes (measured numbers are in `docs/BENCHMARKS.md` once Phase 8 publishes them):

- The worker processes one job at a time and loads models stage by stage (`MM_RESIDENCY=per_stage`), so a 4 GB card works but leaves no room for the LLM; give Ollama its own budget (12 GB+ cards) or point `MM_LLM_BASE_URL_PROD` at another host / an API (`MM_LLM_PROVIDER=anthropic`).
- On CPU only, diarization runs at about 3x real time (an hour of audio takes ~3 hours); ASR is fast on CPU. Set `MM_DEVICE=cpu` and remove the `deploy.resources` GPU blocks if there is no GPU.
- Expect 4-10 meetings a day to need well under one GPU; several workers can run against the same database (`docker compose ... up -d --scale worker=2`) when the queue grows (watch `meetmind_queue_depth`).

### NVIDIA driver and container toolkit

```bash
sudo apt update && sudo apt install -y ubuntu-drivers-common
sudo ubuntu-drivers install            # installs the recommended driver (>= 570)
sudo reboot
nvidia-smi                              # must show the GPU and "CUDA Version: 12.8" or newer

# Docker Engine + Compose plugin
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER" && newgrp docker

# NVIDIA Container Toolkit
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
  | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
  | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
sudo apt update && sudo apt install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker
docker run --rm --gpus all nvidia/cuda:12.8.1-base-ubuntu24.04 nvidia-smi   # GPU visible in containers
```

Firewall: allow only SSH, 80 and 443 (`sudo ufw allow OpenSSH && sudo ufw allow 80,443/tcp && sudo ufw allow 443/udp && sudo ufw enable`).
Docker publishes ports past ufw; `compose.prod.yml` publishes only Caddy (80/443) and Grafana on 127.0.0.1.

## 2. First run

```bash
sudo mkdir -p /opt/meetmind && sudo chown "$USER" /opt/meetmind
git clone <repository> /opt/meetmind && cd /opt/meetmind
cp .env.example .env && chmod 600 .env
```

Edit `.env` (secrets: generate each with `openssl rand -hex 32`):

| Setting | Value |
|---|---|
| `MM_DOMAIN` | the DNS name, e.g. `meetmind.example.com` (A/AAAA record must point at the server) |
| `MM_ACME_EMAIL` | address for Let's Encrypt expiry notices |
| `MM_SECRET_KEY` | 64 hex chars; signs sessions, derives the key for encrypted calendar URLs and API key hashes. Losing it logs everyone out and invalidates API keys and calendar connections. |
| `POSTGRES_PASSWORD` | random |
| `MM_S3_ACCESS_KEY`, `MM_S3_SECRET_KEY` | random (the dev secret is refused by `make prod-up`) |
| `MM_METRICS_TOKEN` | random (Prometheus uses it) |
| `GRAFANA_ADMIN_PASSWORD` | random, only needed with the monitoring profile |
| `HF_TOKEN` | Hugging Face token with access to `pyannote/speaker-diarization-community-1` (accept the model terms first) |
| `MM_LLM_MODEL` | e.g. `qwen3.5:4b` (or larger on a bigger GPU) |

`compose.prod.yml` sets `MM_ENV=production`, `MM_BASE_URL=https://$MM_DOMAIN`, secure cookies,
`MM_TRUST_PROXY=true` and the internal service URLs itself; leave the dev URLs in `.env` alone or
remove them.

```bash
make prod-config                                   # validates compose.prod.yml against .env
make prod-up                                       # builds images, runs migrations, starts the stack
make prod-up PROFILES="--profile monitoring"       # same, plus Prometheus + Grafana
docker compose --env-file .env -f infra/compose/compose.prod.yml exec ollama ollama pull qwen3.5:4b
make prod-ps && make prod-logs
```

Open `https://$MM_DOMAIN/setup` and create the organization and the first admin (or run
`docker compose --env-file .env -f infra/compose/compose.prod.yml run --rm api meetmind setup-admin`).
The first diarization downloads model weights into the `models-data` volume (a few hundred MB).

Meeting capture (Attendee bots) runs as its own stack: see `docs/CAPTURE.md` and `infra/attendee/`.
Its webhook URL is `https://$MM_DOMAIN/api/v1/capture/attendee/webhook`.

## 3. HTTPS

Caddy requests and renews a Let's Encrypt certificate for `MM_DOMAIN` automatically on first
start (HTTP-01/TLS-ALPN challenge, so 80/443 must be reachable). Certificates live in the
`caddy-data` volume; do not delete it (Let's Encrypt rate-limits re-issuance). For an internal
hostname without public DNS, replace the site address in `infra/caddy/Caddyfile` with
`{$MM_DOMAIN} { tls internal ... }` and distribute Caddy's root certificate, or use a DNS-challenge
Caddy build. Caddy also sets HSTS and the security headers listed in `docs/SECURITY.md`, refuses
`/metrics` from outside, and streams Ask answers and long uploads without buffering.

## 4. Sign-in with Google or Microsoft (optional)

Redirect URIs to register:

- Google Cloud Console -> APIs & Services -> Credentials -> OAuth client (Web application):
  `https://$MM_DOMAIN/api/v1/auth/oidc/google/callback` -> `MM_OIDC_GOOGLE_CLIENT_ID/SECRET`.
- Microsoft Entra ID -> App registrations -> New (Web platform):
  `https://$MM_DOMAIN/api/v1/auth/oidc/microsoft/callback`; create a client secret ->
  `MM_OIDC_MICROSOFT_CLIENT_ID/SECRET`. Set `MM_OIDC_MICROSOFT_TENANT` to your tenant ID (GUID).
  With the default `organizations`, Microsoft emails are trusted only when the tenant marks the
  domain as verified (`xms_edov` optional claim; add it under Token configuration).

Users sign in with an account whose email matches an existing MeetMind user; the identity is then
linked. `MM_OIDC_AUTO_PROVISION=true` creates unknown users as members (combine with
`MM_OIDC_ALLOWED_DOMAINS=yourcompany.com`). Restart the API after changing these settings.
Status: implemented and tested with a locally signed identity provider; not yet verified against
real Google/Microsoft tenants (needs the OAuth clients above).

## 5. Monitoring

`--profile monitoring` starts Prometheus (scrapes `api:8000/metrics` every 30 s with
`MM_METRICS_TOKEN`, 30-day retention) and Grafana with a provisioned "MeetMind overview"
dashboard (queue depth and wait, jobs by status, jobs per hour, average stage duration, LLM tokens,
storage). Grafana listens on `127.0.0.1:3000`; open it through an SSH tunnel:
`ssh -L 3000:localhost:3000 user@server` -> http://localhost:3000 (user `admin`).
The admin **Usage** page in MeetMind shows the same data per team and month without Grafana.

## 6. Backups and restore

```bash
make backup                                    # -> /var/backups/meetmind/<UTC timestamp>/
BACKUP_KEEP_DAYS=30 BACKUP_INCLUDE_ENV=1 infra/scripts/backup.sh /srv/backups
```

Each backup contains `meetmind.pgdump` (pg_dump custom format), `storage/` (a mirror of the
bucket through the S3 API), a `MANIFEST` with the Alembic revision, and optionally `env.backup`.
Schedule it nightly with cron and copy the directory off the server (restic, rsync, a cloud
bucket). Database and bucket must come from the same backup.

Restore onto a fresh server (same or newer MeetMind version):

```bash
cd /opt/meetmind
cp /path/to/backup/env.backup .env             # or recreate .env with the SAME MM_SECRET_KEY
make prod-up                                    # creates empty volumes and runs migrations
C="docker compose --env-file .env -f infra/compose/compose.prod.yml"
$C stop api worker
$C exec -T postgres psql -U meetmind -d postgres -c "DROP DATABASE meetmind WITH (FORCE);"
$C exec -T postgres psql -U meetmind -d postgres -c "CREATE DATABASE meetmind OWNER meetmind;"
$C exec -T postgres pg_restore -U meetmind -d meetmind --no-owner < /path/to/backup/meetmind.pgdump
set -a; . ./.env; set +a
docker run --rm --network meetmind-prod -e AWS_ACCESS_KEY_ID="$MM_S3_ACCESS_KEY" \
  -e AWS_SECRET_ACCESS_KEY="$MM_S3_SECRET_KEY" -e AWS_DEFAULT_REGION=us-east-1 \
  -v /path/to/backup:/backup amazon/aws-cli:2.31.0 \
  s3 sync /backup/storage "s3://${MM_S3_BUCKET:-meetmind}" --endpoint-url http://storage:8333
$C run --rm migrate                             # brings an older dump up to the current schema
$C start api worker
```

Test a restore on a spare machine at least once; an untested backup is not a backup.

## 7. Upgrades

```bash
cd /opt/meetmind
make backup                                     # always before upgrading
git pull
make prod-up                                    # rebuilds images; `migrate` runs before api/worker start
make prod-logs
```

Migrations are forward-only in production (no automatic downgrade). To roll back, restore the
backup taken before the upgrade and check out the previous release. Pin image tags with
`MM_IMAGE_TAG=<version>` in `.env` if you build images elsewhere.

## 8. Operations cheat sheet

| Task | Command |
|---|---|
| Status / logs | `make prod-ps`, `make prod-logs` |
| Apply retention now | `docker compose ... exec worker meetmind retention run` (also daily in the worker; policy on Admin -> Data retention) |
| Sync calendars now | `docker compose ... exec worker meetmind calendar sync` (also every 5 min) |
| Reprocess a meeting | `docker compose ... exec worker meetmind reprocess <meeting id> --from asr` |
| GPU visible to the worker | `docker compose ... exec worker meetmind system-info` |
| Shell into the database | `docker compose ... exec postgres psql -U meetmind meetmind` |

(`docker compose ...` = `docker compose --env-file .env -f infra/compose/compose.prod.yml`.)
