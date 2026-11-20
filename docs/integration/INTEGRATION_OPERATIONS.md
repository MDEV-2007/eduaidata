# Integration operations

Desktop operations in general: [../DESKTOP_OPERATIONS.md](../DESKTOP_OPERATIONS.md). Backups:
[../BACKUP_STRATEGY.md](../BACKUP_STRATEGY.md), [../DISASTER_RECOVERY.md](../DISASTER_RECOVERY.md).

## Where to look

| Signal | Where |
|---|---|
| Source state (synthetic / not configured / real not approved / real approved) | Synchronization → Data source; Overview |
| Run status, steps, received / imported / duplicates / rejected | Synchronization → Run progress, Job history |
| Gate reasons | Synchronization → Approval gate (`source_not_configured`, `real_data_not_approved`, `no_active_contract:<dataset>`, …) |
| Per-dataset cursor, last success, last error | Synchronization → Checkpoints |
| Events (correlated by run id) | Logs page, `job_events` |
| Source-side access trail | IlmIldizi logs: `eduexport: page served` / `rejected request` / `rate limited` (key id, IP, dataset, count) |

## Error codes (client)

| Code | Meaning | Retried | Action |
|---|---|---|---|
| network | DNS/TLS/connect/timeout | yes ×4 | wait; check internet; local data keeps working |
| rate_limited | 429 | yes, `Retry-After` | lower frequency; check `EDUEXPORT_RATE_LIMIT_PER_MINUTE` |
| server_error | 5xx | yes ×4 | IlmIldizi health |
| unauthorized | 401 | no | wrong key id/secret, clock skew > 300 s, IP not allowed |
| not_found | 404 | no | export disabled at source (`EDUEXPORT_KEYS` empty) or no manifest (old source) |
| bad_request | 400 | no | invalid cursor/parameter: reset the source's sync state |
| cursor_ahead | 409 | no | source DB restored: verify, then audited `eduintel sync reset` (re-snapshot) |
| invalid_response | malformed body | no | contract mismatch: compare manifest and contracts |

## Read-only probe

`eduintel sync probe [--limit 100]` checks the configured source without importing anything:
manifest compatibility, then one page of `labels`, `assessment_attempts` and
`question_responses` validated in memory against the active contracts (unknown fields,
types, quality rules, PII detectors, fields that must stay empty). The report contains
counts only. A real source is refused while `EI_EDUEXPORT_REAL_DATA_APPROVED` is off; a real
probe writes one audit entry. `--simulator --source <synthetic id>` probes the built-in
simulator. Exit code 0 = no problems, 1 = problems found, 3 = refused.

## Source rollback (purge)

`eduintel sync purge --source <id>` is a dry run: rows per bronze/silver table, raw files,
cursors and pinned gold versions for that source. Run it in the **backup** container (it
needs the backup registry). To execute, take a backup, run a scratch restore of it, then:
`eduintel sync purge --source <id> --execute --confirm-source <id> --backup-id <id> --reason "<why>"`.
It deletes only that source's bronze/silver rows (`organization_id` AND `source_id`) and raw
files, forgets its cursors, keeps `import_jobs` as the audit trail, marks the organization's
approved/pending gold versions `stale`, rebuilds gold from the remaining silver as a new
version awaiting review, and writes one `sync.purge` audit entry. It refuses when gold
versions are pinned by research, when the backup is not verified and restore-tested, or
without the confirmation and a reason.

## Sync failure runbook

1. Open the failed run: the step and error say which dataset and why.
2. Nothing to clean up: the committed cursor did not move; the failed batch's import job is
   settled on the next run; silver deduplicates replays.
3. Fix the cause (table above), then **Start manual sync** or wait for the backoff.
4. `blocked` runs downloaded nothing; read the gate reasons.
5. Repeated `interrupted`: worker restarts or PC sleep during runs; check worker heartbeat.

## Recovery

- PC offline / IlmIldizi down: no action; next tick catches up once.
- Source restored from backup: runs fail with `cursor_ahead` until an owner runs the audited
  reset below; the re-snapshot does not duplicate rows.
- Consumer DB restored: cursors roll back with it; the next run re-pulls from the restored
  cursor (ReplacingMergeTree absorbs overlaps).
- Full reset of one source (audited, owner approval): `eduintel sync reset --source <id> --confirm-source <id> --reason "<why>"` (see ../SYNC_ENGINE.md).

## Credential rotation

1. IlmIldizi: add the new key to `EDUEXPORT_KEYS` beside the old one
   (`old_id:old_secret,new_id:new_secret`, each secret ≥ 32 chars), redeploy.
2. EduIntelligence: set `EI_EDUEXPORT_KEY_ID`/`EI_EDUEXPORT_SECRET` in the stack `.env`,
   recreate `api` and `worker`.
3. Confirm a successful run, then remove the old key from IlmIldizi.
Never paste secrets into tickets, chat, logs or the desktop UI.

## Backup and restore around activation

Before enabling real data and before any upgrade: `eduintel backup run --kind manual`, then
`backup restore <id> --mode scratch` must report `passed`. Rollback = restore `--mode replace`
from that backup (owner approval required).
