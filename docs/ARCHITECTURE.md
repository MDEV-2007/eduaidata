# Architecture

Status: Draft (Phase 0). Decisions referenced as ADR-NNNN live in [adr/](adr/).

## 1. Context

```text
┌────────────────────┐   approved export    ┌──────────────────────────────┐
│ IlmIldizi          │ ───────────────────► │ EduIntelligence              │
│ (source of truth)  │   (batch, signed)    │ ingestion → governance →     │
└────────────────────┘                      │ warehouse → intelligence     │
┌────────────────────┐                      │                              │
│ Other EdTech /     │ ───────────────────► │                              │
│ institutions       │   contract-bound     └──────────────┬───────────────┘
└────────────────────┘                                     │
                                         dashboards / research / EduAPI
```

EduIntelligence never connects to a source database for writes and never reads a source
database directly in Phase 1–3. Sources push (or we pull from) an **export endpoint or
file drop** defined by a data contract ([DATA_CONTRACTS.md](DATA_CONTRACTS.md)).

## 2. Layers

| Layer | Responsibility | Store |
|-------|----------------|-------|
| Ingestion | Receive file/API payload, verify integrity (SHA-256, size, MIME), register job | Object storage (quarantine bucket), PostgreSQL (job) |
| Governance | Contract/schema validation, field classification, legal-basis check, PII stripping, quality checks | In-worker, results in PostgreSQL |
| Processing | Transform, deduplicate, normalize to canonical model | Worker (Polars, streaming/chunked) |
| Warehouse | Bronze → Silver → Gold | ClickHouse |
| Intelligence | Analytics queries, IRT/ML, research, API | ClickHouse (read), PostgreSQL (metadata), object storage (artifacts) |
| Interfaces | Admin, analytics dashboard, research workspace, developer API | Next.js, FastAPI |

### 2.1 Warehouse layers

- **Bronze (quarantine)** — contract-valid rows after identifier removal at the edge,
  before quality and privacy review. Not queryable by analytics roles or EduAPI. Short
  retention (default 30 days). See ADR-0005.
- **Silver** — validated, deduplicated, canonical, pseudonymous where row-level is
  required. Access: Data Engineer, ML Engineer (approved datasets only).
- **Gold** — aggregated, small-cell-suppressed datasets. The only layer exposed to
  dashboards, Organization Admins and EduAPI.

Raw files with direct identifiers are never loaded into ClickHouse. If a source cannot
strip identifiers before export, a separate **secure processing zone** (isolated worker +
bucket, no network egress except to the quarantine bucket) drops them and deletes the
raw file after processing. This zone is out of scope until the legal gate is passed.

## 3. Services (Docker Compose, ADR-0004)

| Service | Tech | Notes |
|---------|------|-------|
| `api` | FastAPI, Uvicorn | REST, OpenAPI, auth, RBAC |
| `worker` | Python, same codebase as `api` | Import pipeline, aggregation, training jobs |
| `scheduler` | Same image as worker | Scheduled batch pulls, retention jobs |
| `dashboard` | Next.js, TypeScript | Talks only to `api` |
| `postgres` | PostgreSQL 16 | Metadata, auth, audit, job state |
| `clickhouse` | ClickHouse | Analytical warehouse |
| `objectstore` | SeaweedFS, S3 API (ADR-0011) | Quarantined uploads; later ML artifacts, exports |
| `redis` | Redis | Job queue + rate limiting only (ADR-0006) |
| `nginx` | Nginx | TLS, routing |

Running today: `postgres`, `clickhouse`, `redis`, `objectstore`, `migrate` (one-shot
Alembic + ClickHouse migrations), `api`, `worker` (arq; also runs the scheduled jobs, so
there is no separate `scheduler`), `dashboard`, `nginx`.
Prometheus, Grafana and Sentry are added in Phase 8 unless needed earlier.
MLflow is added in Phase 5 only (ADR-0007).

## 4. Backend module layout

A modular monolith (ADR-0002): one deployable API + worker, modules with explicit
boundaries. Each module owns its tables and exposes a service interface; other modules do
not query its tables directly.

```text
apps/api/src/eduintel/
  core/            config, db sessions, logging, errors, security primitives
  modules/
    identity/      users, auth, sessions, roles, permissions
    organizations/ tenants, membership
    data_sources/  source registry, contract binding
    contracts/     contract schemas and versions
    ingestion/     upload, job lifecycle, pipeline orchestration
    governance/    classification, legal basis, PII stripping, k-anonymity checks
    quality/       data-quality rules and reports
    datasets/      dataset metadata, versions, lineage
    warehouse/     ClickHouse schema + loaders
    analytics/     aggregate query services
    ml/            model registry, training, inference (Phase 5)
    research/      Phase 6
    api_keys/      EduAPI keys, quotas (Phase 7)
    audit/         append-only audit log
```

Each module: `models.py` (SQLAlchemy), `schemas.py` (Pydantic), `service.py` (business
logic, no HTTP), `router.py` (HTTP only), `repository.py` where queries are non-trivial.

Directories from the original proposal (`ml/experiments`, `data/dbt`, `research/`, etc.)
are created only in the phase that needs them.

## 5. Import pipeline

```text
receive → integrity → contract/schema → classify → privacy → quality
        → transform → dedupe → load (bronze→silver) → aggregate (gold) → report
```

- Each stage is idempotent and records its result on the job.
- Job states: `pending`, `processing`, `completed`, `partially_completed`, `failed`,
  `cancelled`.
- Idempotency key: `(source_id, contract_version, payload_sha256)`. Re-uploading the same
  payload returns the existing job. Row-level dedup uses the contract's natural key and
  ClickHouse `ReplacingMergeTree` on a version column.
- Files are processed in chunks (Polars lazy / PyArrow batches); never fully loaded into
  RAM.
- A failed job never blocks other sources; failures are isolated per job.
- Implemented as two streaming passes (`modules/ingestion/pipeline.py`): pass 1 validates
  the whole file and loads nothing if it finds unknown fields, direct identifiers, a
  record-count mismatch or more than `EI_IMPORT_MAX_REJECT_RATIO` bad rows; pass 2
  re-validates chunk by chunk and loads accepted rows into bronze, then
  `INSERT … SELECT` promotes the job's rows to silver.
- Gold is rebuilt per (organization, is_synthetic) under a PostgreSQL advisory lock, so
  concurrent imports of one tenant serialize only at that step.

## 6. Multi-tenancy

- Every tenant-scoped PostgreSQL row has `organization_id` (FK, NOT NULL, indexed).
- Every ClickHouse table carries `organization_id`; Gold queries are always filtered by
  the caller's permitted organization set, enforced in the service layer, not the router.
- Cross-organization aggregates (platform-wide statistics) are a separate Gold dataset
  with stricter small-cell thresholds.

## 7. Cross-cutting

- **Auth**: JWT access (short TTL) + rotating refresh tokens, Argon2id passwords, MFA for
  privileged roles. EduAPI uses hashed API keys. See [SECURITY.md](SECURITY.md).
- **Audit**: append-only table; data access, exports, permission changes, deletions.
- **Logging**: structured JSON; PII and tokens redacted by a logging filter.
- **Config**: 12-factor, `.env` + Pydantic Settings; no secrets in the repo.

## 8. Open questions

See [ROADMAP.md](ROADMAP.md#phase-0-exit-decisions).
