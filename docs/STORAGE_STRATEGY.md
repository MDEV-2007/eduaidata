# Storage Strategy

## Machine (measured 2026-11-17)

One NVMe SSD, two partitions: `C:` 215.9 GB (≈3 GB free; Docker disk image 39.5 GB lives
here) and `D:` 259.9 GB (≈72 GB free). There is no second physical disk yet, so a local
backup protects against software faults, not against SSD failure — off-site copies
(Telegram archival, external HDD) are required for that.

## Placement

| Data | Location |
|------|----------|
| Docker volumes (PostgreSQL, ClickHouse, SeaweedFS, Redis) | Docker disk image (currently C:) |
| Backups | `EI_BACKUP_HOST_DIR` = `D:/EduIntelligence/backups` |
| Keyring | `EI_KEYRING_HOST_DIR` = `D:/EduIntelligence/keys` (+ offline copy) |

Backup root layout:

```
registry.db                    SQLite registry
archives/<id>/<id>.partNNNN    verified chunks + <id>.manifest.json
staging/<id>/                  temporary, removed after each run
clickhouse/                    ClickHouse BACKUP target (mounted into clickhouse)
restore/<id>/                  temporary, removed after each restore
```

Recommended (user action): move the Docker disk image to `D:` (Docker Desktop →
Settings → Resources → Disk image location) to free C:.

## Guards

- **Disk levels** for the backup volume: `warning` below `EI_DISK_WARNING_GIB` (20),
  `critical` below `EI_DISK_CRITICAL_GIB` (5).
- **Pre-flight space check**: a backup starts only if free space ≥ 3 × the last archive
  size (minimum `EI_BACKUP_MIN_FREE_GIB`, 2 GiB) and stays above the critical level after
  it. Otherwise `InsufficientSpaceError`; the scheduler logs it and retries later.
- Staging and restore directories are always removed in `finally` blocks.
- `eduintel backup storage` reports disk level, local backup bytes, temporary bytes,
  latest verified / archived / restore-tested backup, failed and pending uploads.
