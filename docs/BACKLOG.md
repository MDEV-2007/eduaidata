# Development Backlog

Ordered. IDs are stable. Size: S ≤ 0.5 day, M ≤ 2 days, L ≤ 5 days.

## Phase 0 — remaining

| ID | Item | Size |
|----|------|------|
| P0-01 | Owner review of all Phase 0 docs | S |
| P0-02 | Answer [Phase 0 exit decisions](ROADMAP.md#phase-0-exit-decisions) | S |
| P0-03 | Move accepted ADRs from Proposed to Accepted | S |

## Phase 1 — Infrastructure Foundation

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

Phase 3+ is backlogged after Phase 2 exit.
