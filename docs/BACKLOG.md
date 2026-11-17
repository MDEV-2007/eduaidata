# Development Backlog

Ordered. IDs are stable. Size: S ≤ 0.5 day, M ≤ 2 days, L ≤ 5 days.

## Phase 0 — remaining

| ID | Item | Size |
|----|------|------|
| P0-01 | Owner review of all Phase 0 docs | S |
| P0-02 | Answer [Phase 0 exit decisions](ROADMAP.md#phase-0-exit-decisions) | S |
| P0-03 | Move accepted ADRs from Proposed to Accepted | S |

## Phase 1 — Infrastructure Foundation

Status 2026-11-17: all items implemented. P1-04 ships without worker/redis/minio
(moved to P2-05/P2-04, see ARCHITECTURE section 3). P1-10 uses local shadcn-style
primitives instead of the shadcn CLI. Open follow-ups are in the Phase 1 known-issues list
below.

| ID | Item | Size | Done when |
|----|------|------|-----------|
| P1-01 | `pyproject.toml` (uv), ruff, mypy strict, pytest config | S | `uv run pytest` runs empty suite |
| P1-02 | `apps/api` skeleton: settings (Pydantic), structured JSON logging with redaction filter, error handlers, `/health` + `/ready` | M | Tests for redaction and health |
| P1-03 | SQLAlchemy 2 async session + Alembic; base model with UUID PK, timestamps | S | Migration up/down test |
| P1-04 | `docker-compose.yml`: api, worker, postgres, clickhouse, minio, redis, nginx with healthchecks; `.env.example` | M | `docker compose up` all healthy |
| P1-05 | Identity: users, Argon2id, login, refresh rotation, logout, lockout | L | Auth tests incl. brute-force limit |
| P1-06 | Organizations + memberships + roles + permissions seeded from SECURITY.md matrix | M | Permission matrix test generated from the table |
| P1-07 | Authorization dependency `require(permission, org_scope)` | M | IDOR test template |
| P1-08 | Audit log module (append-only, DB grants) | M | Test that UPDATE/DELETE fail |
| P1-09 | ClickHouse migration runner + connection | S | Applies `0001_init.sql` idempotently |
| P1-10 | `apps/dashboard`: Next.js, Tailwind, shadcn/ui, login page, app shell with sidebar, auth via API | L | Login E2E against real API |
| P1-11 | GitHub Actions: ruff, mypy, pytest (with postgres/clickhouse services), tsc, eslint, gitleaks, pip-audit, docker build | M | Green on PR |
| P1-12 | MFA (TOTP) for privileged roles | M | Tests |

## Phase 2 — Data Platform (synthetic)

| ID | Item | Size |
|----|------|------|
| P2-01 | Data source registry (model, API, UI page) | M |
| P2-02 | Contract YAML schema, loader, JSON Schema generation, lifecycle states | L |
| P2-03 | Synthetic generator for `assessment_attempts` + `question_responses` (seeded, labelled) | M |
| P2-04 | Upload endpoint → MinIO quarantine, integrity check, idempotency key | M |
| P2-05 | Import job state machine + arq worker | M |
| P2-06 | Chunked validation (Polars), quality rules, PII detector | L |
| P2-07 | ClickHouse Bronze/Silver tables, loaders, ReplacingMergeTree dedup | M |
| P2-08 | Gold aggregations with k-suppression | L |
| P2-09 | Dataset versioning + lineage | M |
| P2-10 | Import report + Import Jobs UI page | M |
| P2-11 | Retention jobs (file 7 d, Bronze 30 d) | S |
| P2-12 | Tests: idempotency (import twice = same state), PII leakage, suppression | M |

### Phase 1 known issues / follow-ups

| ID | Item |
|----|------|
| P1-F1 | TOTP secrets are stored in plaintext in PostgreSQL; encrypt at rest (envelope key) |
| P1-F2 | TOTP codes can be replayed inside their 30 s window; store last-used step |
| P1-F3 | Two parallel refreshes from one browser trigger reuse detection and log the user out; add a short grace window |
| P1-F4 | New users get an admin-set initial password; add invitation + forced password change |
| P1-F5 | MFA enrollment shows the secret as text only; add QR rendering |
| P1-F6 | Dashboard has no automated component/E2E tests yet (Playwright) |

## Phase 2 status (2026-11-17)

P2-01 … P2-12 implemented. Exit criteria met on synthetic data: importing the same rows
twice leaves silver unchanged (test), PII uploads load nothing (test), gold cells under
k are suppressed (test), every synthetic row and dataset is flagged.

### Phase 2 known issues / follow-ups

| ID | Item |
|----|------|
| P2-F1 | Subject/topic/question dimensions (names) are not modelled yet; gold shows UUIDs |
| P2-F2 | Parquet ingestion not implemented (ADR-0008 plans it for Phase 3) |
| P2-F3 | Source deletion requests (DATA_GOVERNANCE section 5) not implemented |
| P2-F4 | Gold is fully rebuilt per tenant on each import; make incremental when volumes grow |
| P2-F5 | Discrimination index is uncorrected item-total correlation; IRT calibration is Phase 5 |
| P2-F6 | Browser-side CSV record count counts lines (quoted newlines miscount); user can edit |
| P2-F7 | SeaweedFS ignores lifecycle rules; upload expiry relies on the daily worker cron |
| P2-F8 | Platform-wide gold (k >= 20) does not exist yet; only org-scoped gold (k = 10) |

## Phase 4 status (2026-11-17)

Implemented on synthetic data: versioned additive gold cells, dimension labels (closes
P2-F1), analytics API (overview, trends, subjects, subject detail, topics, questions,
assessments, filters, audited CSV export) and the five Analytics pages. Exit criterion
"real approved data" waits for Phase 3.

### Phase 4 known issues / follow-ups

| ID | Item |
|----|------|
| P4-F1 | Trends are monthly at the finest; daily/weekly cells would be almost all suppressed |
| P4-F2 | API tests write into the same ClickHouse databases as the local stack (isolated by organization id); give tests their own databases |
| P4-F3 | Dashboard has no dark mode; chart palette validated for the light surface only |
| P4-F4 | No platform-wide (cross-organization, k >= 20) analytics yet |
| P4-F5 | Responses whose attempt is missing from silver are excluded from topic cells |
| P4-F6 | Analytics responses are untyped JSON in OpenAPI (`dict`); add response models |
| P4-F7 | Report export is CSV only; PDF reports not implemented |

## Phase 5 status (2026-11-17)

EduAI implemented on synthetic data (docs/ML_STRATEGY.md): registry, Rasch calibration,
performance prediction, review/deploy, inference. Follow-ups: learning-pattern analysis
(clustering/PCA), 2PL/3PL, scheduled retraining, drift monitoring, MLflow with the first
real-data model.

## Phase 6 status (2026-11-17)

EduResearch implemented on synthetic data (docs/RESEARCH.md): catalog, projects,
reproducible pinned analyses, Markdown reports, governed CSV/Parquet exports.

### Phase 6 known issues / follow-ups

| ID | Item |
|----|------|
| P6-F1 | Tests treat attempts as independent; add cluster-robust (by learner) variants |
| P6-F2 | No multiple-comparison correction across analyses in a project |
| P6-F3 | Reports are Markdown only (no PDF/HTML rendering) |
| P6-F4 | No differential-privacy noise on exports; relies on k-suppression |
| P6-F5 | No collaborative roles inside a project (all org researchers can add analyses) |

## Phase 7 status (2026-11-17)

EduAPI v1 implemented (docs/API.md): hashed scoped keys with rotation grace and
revocation, tenant- and data-kind-bound access, k >= 20 plus rounding to 5, per-key Redis
rate limits, daily usage accounting, separate always-on OpenAPI docs.

### Phase 7 known issues / follow-ups

| ID | Item |
|----|------|
| P7-F1 | Usage is written per request (PostgreSQL upsert); batch it for high traffic |
| P7-F2 | No IP allow-lists per key |
| P7-F3 | Public responses are untyped JSON in OpenAPI; add response models and examples |
| P7-F4 | No billing or quota plans (only per-minute rate limits) |

## Phase 8 status (2026-11-17)

Production hardening done (docs/PRODUCTION_READINESS.md): encrypted TOTP secrets, single-use
codes, refresh-race grace (closes P1-F1..F3), Prometheus metrics + alerts + Grafana +
Sentry, encrypted backups with a passing restore drill, load and pipeline baselines (and a
pool-deadlock fix that also closes P7-F1), dependency and secret scans, CSP, production
compose with TLS/HSTS, approval-gated deploy workflow.

Remaining before real data: the owner/legal items in PRODUCTION_READINESS.md §1, then
Phase 3 (IlmIldizi integration).
