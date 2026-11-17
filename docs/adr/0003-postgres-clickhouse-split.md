# ADR-0003: PostgreSQL for metadata, ClickHouse for analytics

Status: Proposed

## Context
Transactional metadata (users, roles, contracts, jobs, audit) needs FKs, constraints and
transactions. Analytical data (attempts, responses, aggregates) needs fast scans and
aggregation over large volumes.

## Decision
- PostgreSQL 16: all OLTP metadata, migrations via Alembic.
- ClickHouse: Bronze/Silver/Gold. `MergeTree` family; `ReplacingMergeTree(version)` for
  dedup on natural keys; `PARTITION BY toYYYYMM(date)` for retention drops; `ORDER BY`
  starting with `(organization_id, subject_id, date)` to match tenant-scoped analytics.
  ClickHouse DDL is versioned as numbered SQL migrations applied by a small runner.
- No analytical queries on PostgreSQL; no metadata in ClickHouse.

## Consequences
+ Each store used for its strength.
- Two migration systems; cross-store consistency via job state machine, not transactions.
- ClickHouse deletes are asynchronous; the deletion flow (DATA_GOVERNANCE section 5) must
  wait for mutation completion before issuing a receipt.
