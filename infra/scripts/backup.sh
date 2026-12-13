#!/usr/bin/env bash
# MeetMind backup: PostgreSQL dump + object storage mirror (+ optional .env copy).
#
#   infra/scripts/backup.sh [BACKUP_DIR]          (default: /var/backups/meetmind)
#   BACKUP_KEEP_DAYS=14 BACKUP_INCLUDE_ENV=1 infra/scripts/backup.sh
#
# Run on the server from any directory; uses the production compose project. Schedule it with
# cron, e.g. "15 2 * * * /opt/meetmind/infra/scripts/backup.sh >> /var/log/meetmind-backup.log 2>&1".
# Copy the backup directory off the server (restic, rsync, cloud bucket): a backup on the same
# disk does not survive a disk failure. Restore steps: docs/DEPLOYMENT.md "Backups and restore".
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BACKUP_DIR="${1:-/var/backups/meetmind}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TARGET="${BACKUP_DIR}/${STAMP}"
COMPOSE=(docker compose --env-file "${ROOT}/.env" -f "${ROOT}/infra/compose/compose.prod.yml")

set -a
# shellcheck disable=SC1091
. "${ROOT}/.env"
set +a
DB="${POSTGRES_DB:-meetmind}"
DB_USER="${POSTGRES_USER:-meetmind}"
BUCKET="${MM_S3_BUCKET:-meetmind}"

umask 077
mkdir -p "${TARGET}"
echo "[$(date -u +%FT%TZ)] backup -> ${TARGET}"

# 1. Database: custom-format dump (compressed, restorable table by table).
"${COMPOSE[@]}" exec -T postgres pg_dump -U "${DB_USER}" -d "${DB}" -Fc --no-owner \
  > "${TARGET}/meetmind.pgdump"
echo "database: $(du -h "${TARGET}/meetmind.pgdump" | cut -f1)"

# 2. Object storage: mirror the bucket through the S3 API on the internal network.
docker run --rm --network meetmind-prod \
  -e AWS_ACCESS_KEY_ID="${MM_S3_ACCESS_KEY}" \
  -e AWS_SECRET_ACCESS_KEY="${MM_S3_SECRET_KEY}" \
  -e AWS_DEFAULT_REGION="${MM_S3_REGION:-us-east-1}" \
  -v "${TARGET}:/backup" \
  amazon/aws-cli:2.31.0 \
  s3 sync "s3://${BUCKET}" "/backup/storage" --endpoint-url http://storage:8333 --only-show-errors
echo "storage: $(du -sh "${TARGET}/storage" 2>/dev/null | cut -f1 || echo 0)"

# 3. Optional: the .env (contains MM_SECRET_KEY, without which encrypted calendar URLs and
#    share/API key hashes cannot be used after a restore). Keep this file as secret as the server.
if [ "${BACKUP_INCLUDE_ENV:-0}" = "1" ]; then
  cp "${ROOT}/.env" "${TARGET}/env.backup"
fi

# 4. Manifest and rotation.
{
  echo "created=${STAMP}"
  echo "database=${DB}"
  echo "bucket=${BUCKET}"
  echo "alembic=$("${COMPOSE[@]}" exec -T postgres psql -U "${DB_USER}" -d "${DB}" -tAc 'select version_num from alembic_version' | tr -d '[:space:]')"
} > "${TARGET}/MANIFEST"
find "${BACKUP_DIR}" -mindepth 1 -maxdepth 1 -type d -mtime "+${KEEP_DAYS}" -exec rm -rf {} +
echo "[$(date -u +%FT%TZ)] backup done"
