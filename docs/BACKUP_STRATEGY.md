# Backup Strategy (v2)

Backup v2 replaces `scripts/backup.sh` (legacy AES-CBC tarball, kept only to read old
archives — see docs/BACKUP_RESTORE.md). Code: `apps/api/src/eduintel/backup/`.

## What is backed up

| Data | Method | Notes |
|------|--------|-------|
| PostgreSQL (system of record) | `pg_dump --format=custom --compress=0` | zstd compresses the whole archive once |
| ClickHouse `ei_silver`, `ei_gold`, `ei_meta` | `BACKUP DATABASE … TO File()` | per-table active row counts recorded |
| Model artifacts (`models/` in object store) | copied as files | |

**Excluded by policy:** `ei_bronze` and raw uploads (quarantine data must not outlive
its retention, docs/DATA_GOVERNANCE.md §4). Encryption keys are never inside an archive.

## Pipeline

```
staging/<id>/ (postgres.dump, clickhouse/, artifacts/, manifest.json)
  -> tar (stream) -> zstd level 3 -> EIBK v1 (AES-256-GCM, 4 MiB segments)
  -> <id>.part0001 … (19 MiB chunks, SHA-256 each)
  -> verify every chunk -> delete single .eibk -> <id>.manifest.json -> registry
```

- **Inner manifest** (`manifest.json` inside the archive): SHA-256 of every file,
  PostgreSQL row counts for 11 tables, ClickHouse part row counts, server versions.
- **Outer manifest** (`<id>.manifest.json` beside the chunks, not encrypted, no PII):
  backup id, kind, key id, sizes, archive SHA-256, chunk list.
- **Registry**: SQLite `registry.db` in the backup root, independent of PostgreSQL so it
  survives a database loss. Statuses: `creating → local_verified → archived` or `failed`.

### EIBK v1 format

```
header  = "EIBK" | version | key_id_len | key_id | nonce_prefix(7) | segment_size(4)
segment = length(4) | ciphertext+tag
nonce   = nonce_prefix(7) | segment_index(4) | final_flag(1)
```

The header is authenticated with every segment. The segment index detects reordering;
the final flag detects truncation and appended data. Any failure raises
`ArchiveIntegrityError` before data is used.

## Compression choice (measured, extratask.md §13.2)

Measured 2026-11-18 in the backup container on the real (synthetic-data) backup
`20261117T135043Z-monthly`: 48.6 MB tar of PostgreSQL dump + ClickHouse backup + models.
Peak RSS of the benchmark process 372 MB (whole tar held in memory for the benchmark; the
real pipeline streams).

| Method | Size | Ratio | Time | Throughput |
|--------|------|-------|------|-----------|
| zstd-1 (all threads) | 24.4 MB | 1.99× | 0.04 s | 1076 MB/s |
| **zstd-3 (all threads) — selected** | 21.8 MB | 2.23× | 0.05 s | 872 MB/s |
| zstd-3 (1 thread) | 21.7 MB | 2.24× | 0.15 s | 302 MB/s |
| zstd-9 (all threads) | 20.0 MB | 2.43× | 0.25 s | 183 MB/s |
| zstd-19 (all threads) | 18.8 MB | 2.59× | 7.94 s | 6 MB/s |
| ZIP deflate-6 | 25.5 MB | 1.91× | 14.02 s | 3 MB/s |
| ZIP deflate-9 | 25.3 MB | 1.92× | 13.29 s | 4 MB/s |

zstd-3 is smaller than ZIP and ~280× faster. zstd-19 saves another 14 % for 160× the CPU
time — not worth it for daily backups (`EI_BACKUP_ZSTD_LEVEL` allows a higher level if
upload size ever matters more than CPU). ClickHouse parts are already compressed (LZ4),
which caps the achievable ratio.

## Keys

- `eduintel backup keygen <id>` writes `<id>.key` (base64 of 32 random bytes) into the
  keyring directory (`EI_KEYRING_HOST_DIR`, default `D:/EduIntelligence/keys`, mounted
  read-only into the backup container). Existing keys are never overwritten.
- **Copy every key to a password manager or offline medium immediately.** Without the key
  no archive made with it can be restored. Keys never go to Telegram, Git or an archive.
- Rotation: create a new id, set `EI_BACKUP_KEY_ID`; keep old keys while any archive uses
  them (the key id is stored in each archive header and in the registry).

## Schedule and retention

A backup holds a PostgreSQL advisory lock for its whole run; ML training jobs check it
and defer themselves by 10 minutes (up to 6 hours), so backups never compete with
training for CPU, RAM or disk (§17). Container CPU/RAM limits and worker concurrency are
configurable (`EI_*_MEMORY`, `EI_*_CPUS`, `EI_WORKER_MAX_JOBS` in `.env.example`).

The `backup` container runs `eduintel backup scheduler`, which checks every 15 minutes
and runs whatever is overdue (a laptop that sleeps never misses a backup for long):

| Kind | Due when |
|------|----------|
| monthly | no verified monthly backup in the current month |
| weekly | last weekly/monthly older than 7 days |
| daily | last verified backup older than 24 h |
| model-release | an ML model was deployed after the last verified backup (§14.1) |

Local retention keeps `EI_BACKUP_LOCAL_KEEP` (default 2) newest local copies. An older
local copy is deleted **only** if it is archived remotely or has another verified copy.
The last verified backup is never deleted.

## External disk

Set `EI_EXTERNAL_BACKUP_HOST_DIR` (e.g. `E:/`) and create an empty file
`.eduintel-external` at the disk root. Without the marker nothing is written (an
unplugged disk must not silently fall back to the internal SSD). Each tick copies every
verified local backup not yet on the disk, verifies every chunk, and records the copy.
External retention (`EI_EXTERNAL_KEEP`, default 8) is independent of Telegram retention
and never removes a backup that exists nowhere else. Status: `/status` in the bot and
Administration → Backups & Storage.

## Commands

```bash
docker compose exec backup eduintel backup run --kind manual
docker compose exec backup eduintel backup list
docker compose exec backup eduintel backup storage
docker compose exec backup eduintel backup restore <id> --mode scratch
```

## Measured (2026-11-17, synthetic data)

Plain 47.3 MB → archive 21.8 MB (2.17×), 2 chunks; backup ≈ 30 s; scratch restore
drill 24 s, 11 PostgreSQL tables and 7 ClickHouse tables (2,567,372 rows) matched.
