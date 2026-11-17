# ADR-0010: Job queue - arq

Status: Proposed

## Context
Import, aggregation and retention jobs must run outside the request cycle. Options:
Celery (mature, heavy, sync-first), RQ (simple, sync), arq (asyncio, Redis, small),
Dramatiq.

## Decision
arq. Job state is the source of truth in PostgreSQL (`import_jobs`); the queue only
carries job IDs. Workers are idempotent, so at-least-once delivery is safe.
Scheduled jobs use arq cron.

## Consequences
+ Async-native, matches FastAPI and SQLAlchemy async.
- Smaller ecosystem than Celery; switching later is cheap because the queue holds only IDs.
