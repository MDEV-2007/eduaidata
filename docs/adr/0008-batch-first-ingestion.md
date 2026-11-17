# ADR-0008: Batch file ingestion first, no Kafka

Status: Proposed

## Decision
Phase 2 supports file upload (CSV, JSONL; Parquet in Phase 3) and an authenticated
`POST` batch endpoint. Scheduled pulls follow. Event streaming (Kafka/Redpanda) is not
introduced until a source needs sub-hour freshness.

## Consequences
+ Simple, auditable, replayable (files kept 7 days).
- Daily freshness only for IlmIldizi initially. Acceptable for analytics.
