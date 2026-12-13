#!/usr/bin/env bash
# Write infra/compose/seaweedfs-s3.prod.json from MM_S3_ACCESS_KEY / MM_S3_SECRET_KEY in .env,
# so production object storage never uses the development credentials.
set -euo pipefail
cd "$(dirname "$0")/../.."
set -a
# shellcheck disable=SC1091
. ./.env
set +a
: "${MM_S3_ACCESS_KEY:?set MM_S3_ACCESS_KEY in .env}"
: "${MM_S3_SECRET_KEY:?set MM_S3_SECRET_KEY in .env}"
if [ "$MM_S3_SECRET_KEY" = "meetmind-dev-secret" ]; then
  echo "Refusing to use the development S3 secret in production; set MM_S3_SECRET_KEY" >&2
  exit 1
fi
umask 077
cat > infra/compose/seaweedfs-s3.prod.json <<EOF
{
  "identities": [
    {
      "name": "meetmind",
      "credentials": [{ "accessKey": "${MM_S3_ACCESS_KEY}", "secretKey": "${MM_S3_SECRET_KEY}" }],
      "actions": ["Admin", "Read", "Write", "List", "Tagging"]
    }
  ]
}
EOF
chmod 644 infra/compose/seaweedfs-s3.prod.json  # read by the container user
echo "Wrote infra/compose/seaweedfs-s3.prod.json"
