# Architecture Decision Records

Format: Context, Decision, Consequences. Status: Proposed | Accepted | Superseded.

| ADR | Title | Status |
|-----|-------|--------|
| [0001](0001-independent-repository.md) | Independent repository and deployment | Accepted |
| [0002](0002-modular-monolith.md) | Modular monolith backend (FastAPI) | Proposed |
| [0003](0003-postgres-clickhouse-split.md) | PostgreSQL for metadata, ClickHouse for analytics | Proposed |
| [0004](0004-docker-compose-first.md) | Docker Compose, no Kubernetes in v1 | Proposed |
| [0005](0005-identifier-removal-at-source.md) | Identifiers removed at source; Bronze is quarantine | Proposed |
| [0006](0006-redis-scope.md) | Redis limited to queue and rate limiting | Proposed |
| [0007](0007-mlflow-deferred.md) | MLflow and PyTorch deferred to Phase 5 | Proposed |
| [0008](0008-batch-first-ingestion.md) | Batch file ingestion first, no Kafka | Proposed |
| [0009](0009-frontend-stack.md) | Next.js + shadcn/ui + ECharts frontend | Proposed |
| [0010](0010-job-queue.md) | Job queue: arq (asyncio, Redis) | Proposed |
| [0011](0011-seaweedfs-object-store.md) | SeaweedFS as local S3-compatible store | Accepted |
| [0012](0012-question-versions-are-separate-items.md) | Question versions are separate items, never merged automatically | Accepted |
