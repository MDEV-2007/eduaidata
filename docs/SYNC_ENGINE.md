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
| Records changed after export | eduexport v1.4.0 change feed (below): corrections are re-sent with a newer `source_revision`, invalid records are removed |
| Deletions | `deletions` feed is pulled after the record datasets; each pseudonym is erased from bronze and silver (`warehouse/erasure.py`), audited as `learners.erased`; gold is rebuilt without them on the next build |

A new gold version is built after imports and stays invisible to analytics until it is
approved in Datasets, exactly as for uploads.

## Change feed (eduexport v1.4.0, G2)

Requires eduexport >= 1.4.0: the source hands out only changes of finished transactions,
in transaction order, so no change is skipped when transactions commit out of order
(`ILMILDIZI_EDUEXPORT_CONTRACT.md` §10). A source reporting an older change feed, or
change-feed state stored from one, is refused with a `source` error and nothing is pulled.

If the source answers HTTP 409 `cursor_ahead`, its database was restored into a new
cluster and transaction ids restarted. The run fails with a `source` error and keeps every
cursor; an operator resets the source's sync state (all `*:changes`, `invalidations` and
`_change_feed` rows) so the next run takes a new head and re-snapshots. Re-imported rows
replace older ones in silver (ReplacingMergeTree); nothing is merged or lost.

When the source offers `change_head`, the engine:

1. stores the head revision `H` (and the contract version) once (`_change_feed` sync state);
2. runs the snapshot through the legacy cursors, adding `source_revision = H` to every row;
3. after both datasets finish, starts `assessment_attempts` / `question_responses` with
   `mode=changes` and `invalidations` from `H`;
4. every run then pulls changes (current state of each touched attempt, with its newest
   `source_revision`) and invalidations (`cheating_flagged`, `attempt_deleted`,
   `answer_deleted`, `not_eligible`, `not_completed`), which are removed from bronze and
   silver in one mutation per table (`warehouse/erasure.invalidate_records`), audited as
   `records.invalidated`.

Ordering: a row with a revision gets `ingest_version = 2^62 + source_revision`
(`ingestion/pipeline.row_version`), so ReplacingMergeTree keeps the newest source state
and revision rows always beat rows imported before revisions existed. Sources without a
change feed keep the import-time version, unchanged. ClickHouse migration `0006` adds the
nullable `source_revision` column (additive).

An empty change page still advances the cursor (all touched attempts may be ineligible).
Re-running is idempotent (`tests/test_sync.py::test_change_feed_applies_corrections_and_invalidations`).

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
