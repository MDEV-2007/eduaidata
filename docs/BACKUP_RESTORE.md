# Backup & Restore

> **Legacy.** `scripts/backup.sh` / `restore.sh` are superseded by Backup v2
> (docs/BACKUP_STRATEGY.md, docs/DISASTER_RECOVERY.md). Keep them only to restore
> archives made before 2026-11-17.

## What is backed up

| Data | How | Why |
|------|-----|-----|
| PostgreSQL (users, roles, audit log, sources, contracts, jobs, dataset versions, model registry, research, API keys) | `pg_dump -Fc` | system of record |
| ClickHouse `ei_silver`, `ei_gold`, `ei_meta` | native `BACKUP DATABASE … TO File()` | warehouse; gold versions pinned by research must survive |
| Model artifacts (`models/` in the object store) | `eduintel backup-artifacts` (tar) | deployed models must be restorable |

**Excluded by policy:** `ei_bronze` (30-day quarantine) and raw uploads (7-day quarantine).
Backups must not keep quarantined data longer than its retention
(docs/DATA_GOVERNANCE.md §4).

## Running a backup

```bash
scripts/backup.sh
```

Output: `var/backups/<UTC>.tar.enc` + `.sha256`. The archive is encrypted with
AES-256-CBC (PBKDF2, 200,000 iterations) using `EI_BACKUP_PASSPHRASE`; it contains a
`manifest.json` with the SHA-256 of every file and the code version. Archives older than
`BACKUP_RETENTION_DAYS` (default 35) are deleted.

Schedule it daily (cron / systemd timer on the host) and copy the `.tar.enc` files
off-host. Store the passphrase separately from the backups (password manager / secret
store) — without it the archives cannot be restored.

## Restore drill (no impact on live data)

```bash
scripts/restore.sh var/backups/<UTC>.tar.enc --scratch
```

Verifies the archive checksum and manifest, restores PostgreSQL into `restore_check` and
ClickHouse into `restore_ei_*`, compares row counts with the live system, counts model
artifacts, then drops the scratch copies. Warehouse counts must match exactly.

**Drill result 2026-11-17 (local stack):** passed in 23 s — archive 28.8 MB, 511 files;
PostgreSQL tables and ClickHouse silver (1,527,913 rows) and gold (23,630 cells) matched;
2 model artifacts present.

Run the drill monthly and after every schema migration.

## Disaster recovery

```bash
scripts/restore.sh var/backups/<UTC>.tar.enc --replace
```

Stops api and worker, overwrites PostgreSQL and the three ClickHouse databases, restores
model artifacts, restarts. Afterwards:

1. Replay every source deletion request received after the backup timestamp
   (docs/DATA_GOVERNANCE.md §5) before re-opening access.
2. Re-run the restore drill against a fresh backup.
3. Record the incident in the audit trail (who, when, which archive).

RPO = time since the last backup (24 h with a daily schedule); RTO ≈ minutes for the
current data volume (restore drill time).
