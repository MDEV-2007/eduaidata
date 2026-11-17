# Performance

Measured 2026-11-17 on the local Docker Compose stack (Windows 11, Docker Desktop/WSL2,
one host, no tuning), synthetic data. These are baselines, not production capacity.

## EduAPI / analytics (scripts/loadtest.py)

Run inside the api container (bypasses nginx per-IP limits), single uvicorn worker,
endpoints rotated: `/overview`, `/subjects`, `/topics`, `/questions?limit=50`, `/trends`.
Gold version with ~110 cells for the tenant.

| Concurrency | Requests / s | p50 | p95 | p99 | Errors |
|---|---|---|---|---|---|
| 1 | 62 | 15.5 ms | 22.1 ms | 27.8 ms | 0 |
| 20 | 114 | 170 ms | 240 ms | 265 ms | 0 |
| 50 | 109 | 444 ms | 639 ms | 742 ms | 0 |

Throughput saturates at ~110 req/s per API process (CPU-bound JSON and aggregation in
Python); latency then grows with queueing. Scale by running more API replicas behind
nginx (each replica keeps its own metrics and usage buffer; Prometheus scrapes each).

**Defect found and fixed by this test:** usage accounting opened a second database
session per request while the request's session was still checked out; at 20 concurrent
requests the pool (10 + 10) deadlocked until its 30 s timeout. Usage is now buffered in
memory and flushed every 10 s, and the pool is 20 + 20 with a 10 s timeout.

## Import pipeline

| Dataset | Rows | File | Processing | Throughput |
|---|---|---|---|---|
| assessment_attempts | 36,080 | 17.2 MB | 1.9 s | 18,600 rows/s |
| question_responses | 721,600 | 202.7 MB | 28.1 s | 25,700 rows/s |

Processing = two validation passes, bronze load, silver promotion, gold rebuild for the
tenant. Peak memory during the run: worker 280 MiB, ClickHouse 640 MiB (chunked
processing keeps worker memory flat; `EI_IMPORT_CHUNK_ROWS` = 50,000).

## Restore

Restore drill of 1.5 M silver rows + 23,630 gold cells: 23 s (docs/BACKUP_RESTORE.md).

## Re-running

```bash
docker compose exec -T -e LT_KEY=<synthetic key with a high per-minute limit> \
  -e LT_CONCURRENCY=20 -e LT_SECONDS=30 api python - < scripts/loadtest.py
```
