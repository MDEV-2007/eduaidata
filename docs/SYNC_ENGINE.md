# Pull Sync Engine

Code: `apps/api/src/eduintel/modules/sync/` — `client.py` (signed eduexport client),
`engine.py` (checkpointed pull), `simulator.py` (synthetic eduexport server),
`runner.py` (configured source), worker cron `sync_eduexport`.
Protocol and fields: [ILMILDIZI_EDUEXPORT_CONTRACT.md](ILMILDIZI_EDUEXPORT_CONTRACT.md).

## Flow per run

1. Guard: the target data source must be active; a **non-synthetic** source is refused
   unless `EI_EDUEXPORT_REAL_DATA_APPROVED=true` (set only after the legal gate and
   explicit approval).
2. `labels` are pulled and upserted (same PII check as the labels API).
3. For `assessment_attempts`, then `question_responses`:
   - settle a pending batch left by an interrupted run;
   - fetch pages (≤ 5000 records) from the committed cursor until a batch of
     `EI_EDUEXPORT_BATCH_RECORDS` (default 50 000) is full or the source has no more;
   - write the batch as JSONL and pass it through the **normal ingestion path**
     (`ingestion.service.intake`: active contract, checksum, unknown-field rejection, PII
     detectors, quality rules, bronze → silver → gold);
   - store `pending_job_id` + `pending_cursor`, process the job, and only on
     `completed` / `partially_completed` move `cursor` forward.
4. `deletions` are pulled and the listed learners erased from bronze and silver.
5. The data source's `last_successful_sync_at` / `last_failed_sync_at` and an audit entry
   (`sync.completed` / `sync.failed`, counts only) are written.

## Guarantees

| Situation | Behaviour |
|-----------|-----------|
| Source down / HTTP error | run stops, cursor unchanged, next run retries |
| Crash after a batch was stored | next run finishes the pending job, then advances |
| Import job failed (contract, quality) | cursor unchanged, error recorded; fix and rerun |
| Same batch fetched twice | identical checksum → existing job reused; natural-key upserts in silver |
| Records changed after export | not detected by the cursor (no `updated_at` in IlmIldizi, gap G2); 30-day re-read window is **not implemented yet** |
| Deletions | `deletions` feed is pulled after the record datasets; each pseudonym is erased from bronze and silver (`warehouse/erasure.py`), audited as `learners.erased`; gold is rebuilt without them on the next build |

A new gold version is built after imports and stays invisible to analytics until it is
approved in Datasets, exactly as for uploads.

## Configuration

```
EI_EDUEXPORT_URL=https://...           # https required
EI_EDUEXPORT_KEY_ID=...
EI_EDUEXPORT_SECRET=...                # HMAC key, never logged
EI_EDUEXPORT_SOURCE_ID=<data source uuid>
EI_EDUEXPORT_INTERVAL_HOURS=6
EI_EDUEXPORT_REAL_DATA_APPROVED=false
```

Unset = disabled. Commands:

```bash
docker compose exec worker eduintel sync run                    # configured source
docker compose exec worker eduintel sync demo --source <id>     # synthetic source + simulator
```

## Status

Built and tested only against the synthetic simulator (`tests/test_sync.py`). No
IlmIldizi endpoint exists yet; implementing it in the IlmIldizi repository, connecting to
IlmIldizi production and importing real learner data each require separate explicit
authorization.
