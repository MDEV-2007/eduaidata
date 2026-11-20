# Integration architecture: IlmIldizi → EduIntelligence

```
IlmIldizi (Django, prod DB)                         EduIntelligence (Windows PC, Docker)
 eduexport app ── HTTPS, HMAC-signed GET ──►  sync client ─► engine ─► ingestion pipeline
 (read-only views, allowlists,                 (retry, codes,   (gate,     (contract + PII
  rate limit, audit log)                        guard)          manifest)   validation)
                                                                    │
                                    PostgreSQL (sync_states, import_jobs, job_runs, audit)
                                    ClickHouse  bronze → silver (ReplacingMergeTree) → gold
                                                                    │
                                              Desktop app / dashboards (read only)
```

No direct database connection between the systems; no SQL from either side to the other.

## Dependency map

| # | Area | IlmIldizi (`django-test-bot`) | EduIntelligence (`eduaidata`) |
|---|---|---|---|
| 1 | Source data | `tests_app` Attempt/AttemptAnswer, `accounts` profiles | — |
| 2 | Export API | `backend/eduexport/views.py`, `export.py` (pages, FIELDS, manifest), `urls.py` | — |
| 3 | Authentication | `eduexport/auth.py` (HMAC, ±300 s, key ids, IP allowlist), settings `EDUEXPORT_*` | `modules/sync/client.py` (signing, HTTPS-only) |
| 4 | Change tracking | `eduexport/models.py` ExportChange/ExportTombstone, `triggers.py` (PostgreSQL), `signals.py` | `modules/sync/engine.py` change feed, invalidations, deletions |
| 5 | Consumer | — | `sync/engine.py`, `sync/runner.py`, `ingestion/pipeline.py`, `data_sources` contracts |
| 6 | Destinations | — | PostgreSQL `sync_states`, `import_jobs`; ClickHouse `ei_bronze/ei_silver/ei_gold` |
| 7 | Scheduling, recovery | — | `modules/scheduler/service.py` (tick, gate, backoff), `modules/jobs` (runs, heartbeats, stale recovery), `worker.py` |
| 8 | Monitoring, audit | structured log per page (key id, IP, dataset, count; never content) | `job_events`, audit log `sync.completed/failed`, desktop pages |

## Sync lifecycle (one run)

1. Scheduler tick (every 10 min) or manual run → approval gate (source configured, active,
   synthetic or `EI_EDUEXPORT_REAL_DATA_APPROVED`, active contracts) → `job_runs` row.
2. Engine re-checks the gate, installs it as the client **guard** (runs before every HTTP
   request) and fetches the **manifest**: major version 1, `is_synthetic` matches the source,
   required datasets offered — otherwise the run fails with nothing requested.
3. labels → change head → snapshot (first time) or change feed → invalidations → deletions.
4. Per batch: pages are fetched (retry: network/429/5xx, backoff 2-4-8 s, `Retry-After`
   honoured, 4 attempts), checked for `is_synthetic`, de-duplicated by natural key, gate
   re-checked, then imported (contract + PII validation) as one import job.

## Commit protocol

`sync_states.pending_job_id` + `pending_cursor` are written with the import job; the cursor
moves to `pending_cursor` only after the job completes. A failed or interrupted batch
leaves the committed cursor unchanged and the next run settles or retries it; silver is a
ReplacingMergeTree on the natural key, so a replayed batch never duplicates rows.

## Offline behaviour

Local PostgreSQL/ClickHouse keep serving dashboards without IlmIldizi or internet. A failed
run backs off (30 min → 2 h → 6 h); after downtime the scheduler runs once (catch-up), not
once per missed interval.

## Credentials

The service key lives only in the stack's `.env` (server side, ACL'd to the user). The
desktop UI shows whether a key is configured and the export **host** only; the Electron
renderer never receives the secret (decision: no credential entry in the UI, so secrets
never cross IPC). Rotation: [INTEGRATION_OPERATIONS.md](INTEGRATION_OPERATIONS.md#credential-rotation).
