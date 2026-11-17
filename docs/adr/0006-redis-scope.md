# ADR-0006: Redis limited to queue and rate limiting

Status: Proposed

## Decision
Redis is used for the job queue (ADR-0010) and rate-limit counters only. Analytics
caching is added only when a measured slow query justifies it. No Redis in modules that
do not need it. No business data persisted in Redis.

## Consequences
Losing Redis loses queued (not running) jobs; jobs are re-enqueued from PostgreSQL state
on worker start.
