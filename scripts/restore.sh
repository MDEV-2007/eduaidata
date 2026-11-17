#!/usr/bin/env bash
# Restore a backup made by scripts/backup.sh (docs/BACKUP_RESTORE.md).
#
#   scripts/restore.sh var/backups/<ts>.tar.enc --scratch   # drill: restore beside live data
#   scripts/restore.sh var/backups/<ts>.tar.enc --replace   # disaster recovery: overwrite
#
# --scratch restores PostgreSQL into database "restore_check" and ClickHouse databases as
# restore_ei_silver / restore_ei_gold / restore_ei_meta, verifies them against the
# manifest and live counts, then drops them. It never touches live data.
# --replace stops api/worker, restores over the live databases and artifacts, and restarts.
set -euo pipefail

cd "$(dirname "$0")/.."
ARCHIVE="${1:?usage: scripts/restore.sh <archive.tar.enc> --scratch|--replace}"
MODE="${2:?usage: scripts/restore.sh <archive.tar.enc> --scratch|--replace}"
set -a
# shellcheck disable=SC1091
. ./.env
set +a
: "${EI_BACKUP_PASSPHRASE:?set EI_BACKUP_PASSPHRASE in .env}"

sha256sum -c "$ARCHIVE.sha256"
STAMP="restore-$(date -u +%Y%m%dT%H%M%SZ)"
WORK="var/backups/$STAMP"
mkdir -p "$WORK"
trap 'rm -rf "$WORK" "var/backups/clickhouse/$STAMP"' EXIT
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass env:EI_BACKUP_PASSPHRASE -in "$ARCHIVE" \
  | tar -C "$WORK" -xf -
(cd "$WORK" && python - <<'PY'
import hashlib, json, pathlib, sys
manifest = json.loads(pathlib.Path("manifest.json").read_text())
bad = [f for f, digest in manifest["files"].items()
       if hashlib.sha256(pathlib.Path(f.lstrip("*")).read_bytes()).hexdigest() != digest]
if bad:
    sys.exit(f"manifest mismatch: {bad[:5]}")
print(f"manifest ok: {len(manifest['files'])} files, created {manifest['created_at']}")
PY
)
cp -r "$WORK/clickhouse" "var/backups/clickhouse/$STAMP"

PSQL=(docker compose exec -T postgres psql -U "$POSTGRES_USER" -v ON_ERROR_STOP=1 -qAt)
CH=(docker compose exec -T clickhouse clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD")
TABLES_PG="users organizations audit_logs data_sources data_contracts import_jobs dataset_versions ml_model_versions research_analyses api_keys"

if [ "$MODE" = "--scratch" ]; then
  "${PSQL[@]}" -d "$POSTGRES_DB" -c "DROP DATABASE IF EXISTS restore_check" -c "CREATE DATABASE restore_check"
  docker compose exec -T postgres pg_restore -U "$POSTGRES_USER" -d restore_check --no-owner < "$WORK/postgres.dump"
  for db in ei_silver ei_gold ei_meta; do
    "${CH[@]}" -q "DROP DATABASE IF EXISTS restore_$db SYNC"
  done
  "${CH[@]}" -q "RESTORE DATABASE ei_silver AS restore_ei_silver, DATABASE ei_gold AS restore_ei_gold, DATABASE ei_meta AS restore_ei_meta FROM File('$STAMP/')" > /dev/null

  echo "table                        live   restored"
  status=0
  for t in $TABLES_PG; do
    live=$("${PSQL[@]}" -d "$POSTGRES_DB" -c "SELECT count(*) FROM $t")
    restored=$("${PSQL[@]}" -d restore_check -c "SELECT count(*) FROM $t")
    printf "pg.%-25s %6s %10s\n" "$t" "$live" "$restored"
  done
  for t in ei_silver.assessment_attempts ei_silver.question_responses ei_gold.performance_cells ei_gold.question_cells; do
    final=""
    case "$t" in ei_silver.*) final="FINAL" ;; esac  # silver is ReplacingMergeTree
    live=$("${CH[@]}" -q "SELECT count() FROM $t $final")
    restored=$("${CH[@]}" -q "SELECT count() FROM restore_$t $final")
    printf "ch.%-25s %6s %10s\n" "${t#ei_}" "$live" "$restored"
    [ "$live" = "$restored" ] || status=1
  done
  artifacts=$(tar -tf "$WORK/artifacts.tar" | grep -c '^models/' || true)
  echo "model artifacts in backup: $artifacts"
  "${PSQL[@]}" -d "$POSTGRES_DB" -c "DROP DATABASE restore_check"
  for db in ei_silver ei_gold ei_meta; do "${CH[@]}" -q "DROP DATABASE restore_$db SYNC"; done
  # Warehouse counts must match exactly; PostgreSQL may have grown since the backup (audit log).
  [ "$status" = 0 ] && echo "RESTORE DRILL PASSED" || { echo "RESTORE DRILL FAILED"; exit 1; }
elif [ "$MODE" = "--replace" ]; then
  read -r -p "This overwrites LIVE data with the backup. Type 'restore' to continue: " answer
  [ "$answer" = "restore" ] || exit 1
  docker compose stop api worker
  docker compose exec -T postgres pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner < "$WORK/postgres.dump"
  for db in ei_silver ei_gold ei_meta; do "${CH[@]}" -q "DROP DATABASE IF EXISTS $db SYNC"; done
  "${CH[@]}" -q "RESTORE DATABASE ei_silver, DATABASE ei_gold, DATABASE ei_meta FROM File('$STAMP/')" > /dev/null
  docker compose start api
  docker compose exec -T api eduintel restore-artifacts < "$WORK/artifacts.tar"
  docker compose start worker
  echo "Restored. Replay source deletion requests issued after the backup before reopening access."
else
  echo "mode must be --scratch or --replace" >&2
  exit 2
fi
