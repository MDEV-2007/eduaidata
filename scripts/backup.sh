#!/usr/bin/env bash
# Encrypted backup of everything needed to rebuild the platform (docs/BACKUP_RESTORE.md).
#
#   scripts/backup.sh            # run from the repository root, stack running
#
# Contents: PostgreSQL (all metadata, audit log, registry), ClickHouse silver + gold + meta,
# model artifacts. Not included by policy: bronze quarantine (30-day TTL) and raw uploads
# (7-day quarantine) - they must not outlive their retention in backups.
# Output: var/backups/<UTC timestamp>.tar.enc (AES-256-CBC, PBKDF2, EI_BACKUP_PASSPHRASE).
set -euo pipefail

cd "$(dirname "$0")/.."
set -a
# shellcheck disable=SC1091
. ./.env
set +a
: "${EI_BACKUP_PASSPHRASE:?set EI_BACKUP_PASSPHRASE in .env}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-35}"

TS="$(date -u +%Y%m%dT%H%M%SZ)"
WORK="var/backups/work-$TS"
mkdir -p "$WORK" var/backups/clickhouse
trap 'rm -rf "$WORK"' EXIT

echo "[1/4] PostgreSQL"
docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$WORK/postgres.dump"

echo "[2/4] ClickHouse (silver, gold, meta)"
docker compose exec -T clickhouse clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" \
  -q "BACKUP DATABASE ei_silver, DATABASE ei_gold, DATABASE ei_meta TO File('$TS/')" > /dev/null
mv "var/backups/clickhouse/$TS" "$WORK/clickhouse"

echo "[3/4] Model artifacts"
docker compose exec -T api eduintel backup-artifacts > "$WORK/artifacts.tar"

echo "[4/4] Manifest, archive, encryption"
{
  echo "{"
  echo "  \"created_at\": \"$TS\","
  echo "  \"code_version\": \"$(git rev-parse --short HEAD 2>/dev/null || echo unknown)\","
  echo "  \"files\": {"
  (cd "$WORK" && find . -type f ! -name manifest.json -print0 | sort -z | xargs -0 sha256sum) \
    | awk '{f=$2; sub(/^\*/, "", f); printf "%s    \"%s\": \"%s\"", (NR>1?",\n":""), f, $1} END {print ""}'
  echo "  }"
  echo "}"
} > "$WORK/manifest.json"
tar -C "$WORK" -cf - . | openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt \
  -pass env:EI_BACKUP_PASSPHRASE -out "var/backups/$TS.tar.enc"
sha256sum "var/backups/$TS.tar.enc" > "var/backups/$TS.tar.enc.sha256"

find var/backups -maxdepth 1 -name '*.tar.enc*' -mtime "+$RETENTION_DAYS" -print -delete
echo "Backup written: var/backups/$TS.tar.enc"
