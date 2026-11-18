# Disaster Recovery

Command-by-command steps: [RESTORE_PROCEDURES.md](RESTORE_PROCEDURES.md).

Restores use only verified chunks, the outer manifest and the key. The registry is
helpful but can be rebuilt from `<id>.manifest.json` files.

## 1. Restore drill (scratch, safe)

```bash
docker compose exec backup eduintel backup restore <id> --mode scratch
```

Steps: verify every chunk SHA-256 → reassemble and check the archive SHA-256 → decrypt
and authenticate (EIBK) → decompress and untar (`data` filter) → verify every file
against the inner manifest → restore PostgreSQL into `restore_check` and ClickHouse into
`restore_ei_*` → compare row counts with those recorded at backup time → drop the copies.
On success the registry records `restore_tested_at`. Run a drill at least monthly.

## 2. Replace live data

```bash
docker compose exec backup eduintel backup restore <id> --mode replace \
  --i-understand-this-overwrites-live-data
```

The CLI first takes and verifies a `pre-restore` backup, then runs `pg_restore --clean`,
drops and restores the ClickHouse databases, puts model artifacts back and re-counts rows.
Stop `api` and `worker` before replacing, start them after.

## 3. Total loss (new machine)

1. Install Docker, clone the repository, create `.env` from `.env.example`.
2. Put the key file(s) from the offline copy into `EI_KEYRING_HOST_DIR`.
3. From an external disk: copy the backup's chunks and `<id>.manifest.json` into
   `EI_BACKUP_HOST_DIR/archives/<id>/`. From Telegram: save `<id>.index.json` from the
   private channel (chunks are downloaded in step 4).
4. `docker compose up -d` (migrations run). If the chunks come from Telegram, register the
   backup with `eduintel backup import-index <id>.index.json` (docs/TELEGRAM_ARCHIVAL.md);
   then run a `replace` restore (it downloads and verifies missing chunks first).

## Failure handling

| Symptom | Meaning | Action |
|---------|---------|--------|
| `missing or corrupt chunks: [n]` | chunk absent or checksum differs | fetch that chunk from another copy |
| `ArchiveIntegrityError` | wrong key, tampering, truncation | check key id; use another copy |
| `file failed manifest verification` | archive content damaged | use another backup |
| `row counts differ` | restore incomplete | do not use; investigate, try previous backup |

Never delete the last verified backup, and never delete a local copy before a remote
copy is verified.
