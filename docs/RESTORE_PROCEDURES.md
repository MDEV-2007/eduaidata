# Restore Procedures

Step-by-step commands. Background, failure meanings and disaster scenarios:
[DISASTER_RECOVERY.md](DISASTER_RECOVERY.md). All commands run in the backup container:
`docker compose exec backup eduintel backup ...`.

## Before any restore

1. `eduintel backup list` — pick a backup; prefer `archived` with `restore_tested` set.
2. Check the key: `ls <keyring>/` must contain the backup's key id (shown in the list
   and in `<id>.manifest.json`). Without it the backup cannot be decrypted — Telegram
   and backups never contain keys.
3. Check free space: `eduintel backup storage` (a restore needs about 3× the archive).

## A. Test restore (safe, monthly)

```bash
eduintel backup restore <id> --mode scratch
```

Restores into `restore_check` (PostgreSQL) and `restore_ei_*` (ClickHouse), compares row
counts with the manifest, drops the copies, records `restore_tested_at`. If the chunks are
not on disk and Telegram is configured, they are downloaded and verified first.
From Telegram: send `/restore <id>`, then `/restore <id> confirm` to the bot (scratch only).

## B. Restore from Telegram explicitly

```bash
eduintel backup fetch <id>          # downloads chunks, verifies each SHA-256
eduintel backup restore <id> --mode scratch
```

## C. Replace live data

1. Stop writers: `docker compose stop api worker`.
2. ```bash
   eduintel backup restore <id> --mode replace --i-understand-this-overwrites-live-data
   ```
   A verified `pre-restore` backup is taken first; then `pg_restore --clean`, ClickHouse
   databases are dropped and restored, model artifacts are put back, rows re-counted.
3. Start writers: `docker compose start api worker`; open the dashboard and check
   Datasets (approved gold version) and Backups & Storage.

Not available from Telegram by design.

## D. New machine (registry lost)

1. Install, clone, create `.env`, put key files into `EI_KEYRING_HOST_DIR`.
2. `docker compose up -d` (migrations run).
3. Get the backup:
   - Telegram: save `<id>.index.json` from the channel, then
     `eduintel backup import-index /backups/<id>.index.json`;
   - external disk: copy `eduintel-backups/<id>/` to `EI_BACKUP_HOST_DIR/archives/<id>/`,
     then `eduintel backup import-manifest /backups/archives/<id>/<id>.manifest.json`
     (every chunk is checksum-verified before it is registered).
4. Procedure C.

## After any restore

- Run procedure A on the newest backup within a week.
- Check the import jobs page and Datasets for the expected approved gold version.
