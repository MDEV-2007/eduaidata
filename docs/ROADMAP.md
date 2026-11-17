# Roadmap

Each phase ends with explicit exit criteria. A phase does not start until the previous
one's criteria are met.

## Phase 0 — Discovery & Architecture

Deliverables: architecture, governance, security, data dictionary, contracts, ADRs,
IlmIldizi discovery plan, backlog.

Exit: documents reviewed by the owner; [Phase 0 exit decisions](#phase-0-exit-decisions)
answered.

## Phase 1 — Infrastructure Foundation

Docker Compose (api, worker, dashboard, postgres, clickhouse, minio, redis, nginx);
FastAPI skeleton with module layout; Alembic; Next.js shell with auth; users,
organizations, roles, permissions; audit log; structured logging; GitHub Actions
(lint, types, tests, gitleaks, docker build).

Exit: `docker compose up` brings up a healthy stack; login + RBAC enforced with tests;
CI green.

## Phase 2 — Data Platform (synthetic only)

Source registry, contract loader, upload + job lifecycle, CSV/JSONL ingestion, schema and
quality validation, PII detector, Bronze/Silver/Gold ClickHouse schemas, dedup,
dataset versioning + lineage, import reports, synthetic data generator.

Exit: synthetic dataset imported twice produces identical warehouse state (idempotency
test); PII leakage test passes; every dataset marked `is_synthetic`.

## Phase 3 — IlmIldizi Integration

Source audit (authorized), field mapping, export adapter inside IlmIldizi, source-side
pseudonymization, contract approval, integration tests against a staging copy.

Exit: legal gate signed; first real batch lands in Silver; Gold passes suppression tests.
**Blocked until the legal gate is passed.**

## Phase 4 — EduAnalytics

Overview, subject, topic, assessment, question and trend analytics on Gold; filters;
CSV/PDF report export.

## Phase 5 — EduAI

Feature pipelines, IRT (Rasch/2PL) calibration for questions, first performance model with
baseline comparison, MLflow, model registry, inference API, bias and leakage checks.

## Phase 6 — EduResearch

Dataset catalog, research workspace, statistical tools, governed exports, reproducible
reports.

## Phase 7 — EduAPI

API keys, scopes, rate limits, usage analytics, versioned public docs.

## Phase 8 — Production Hardening

Load tests, security audit, backup/restore drill, Prometheus/Grafana/Sentry, deployment
runbook, production-readiness review.

## Phase 0 exit decisions

Decisions or information needed from the owner before Phase 1 / Phase 3:

| # | Question | Needed for |
|---|----------|-----------|
| 1 | GitHub org/repo name and visibility (private recommended) | Phase 1 |
| 2 | Hosting: same Contabo VPS as IlmIldizi, separate VPS, or Uzbekistan-based provider (data localization) | Phase 1 deploy, Phase 3 |
| 3 | Domain/subdomain for dashboard and API | Phase 1 deploy |
| 4 | Who is data controller for IlmIldizi learner data, and is a DPO appointed | Phase 3 |
| 5 | Lawyer review of ZRU-547 obligations (localization, minors, registration) | Phase 3 |
| 6 | Explicit authorization to audit the IlmIldizi codebase models (read-only) | Phase 3 discovery |
| 7 | Whether IlmIldizi will accept an export endpoint/command added to its code | Phase 3 |
| 8 | Confirm k-thresholds (10 org / 20 platform) and retention defaults | Phase 2 |
| 9 | Dashboard UI language(s): Uzbek, Russian, English | Phase 1 frontend |
