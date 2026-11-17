# EduIntelligence

Education Data & AI Infrastructure Platform.

EduIntelligence ingests education data from approved sources, validates it, removes or
aggregates personal data, and turns it into analytics, psychometric insight, research
datasets and ML models. It is an independent product: its own repository, database,
deployment and configuration. IlmIldizi is the first source system, not a dependency.

> IlmIldizi teaches. EduIntelligence turns education data into knowledge, analysis and
> intelligent products.

## Status

**Phase 1 — Infrastructure Foundation** is implemented: API (auth, MFA, RBAC,
organizations, users, audit log), dashboard shell, PostgreSQL, ClickHouse layers, Docker
Compose, CI. No data pipeline yet and no real data.

| Phase | Scope | Status |
|-------|-------|--------|
| 0 | Discovery & architecture | Done (exit decisions open) |
| 1 | Infrastructure foundation | Done, pending review |
| 2 | Data platform (synthetic data) | Not started |
| 3 | IlmIldizi integration | Blocked on legal/data-contract approval |
| 4–8 | Analytics, AI, Research, API, Hardening | Not started |

See [docs/ROADMAP.md](docs/ROADMAP.md) and [docs/BACKLOG.md](docs/BACKLOG.md).

## Quick start (local)

```bash
cp .env.example .env            # then replace every CHANGE_ME
docker compose up -d --build    # postgres, clickhouse, migrate, api, dashboard, nginx
docker compose exec api eduintel create-superadmin --email you@example.com --name "Your Name"
```

Open http://localhost:8080 (port from `HTTP_PORT`). The super admin must enroll TOTP MFA
on first login before privileged permissions activate.

API tests (needs the databases exposed by `docker-compose.dev.yml`):

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d postgres clickhouse
cd apps/api && uv sync && EI_TEST_DATABASE_URL=postgresql+asyncpg://USER:PASS@127.0.0.1:5442/eduintel uv run pytest
```

## Products

- **EduAnalytics** — aggregated education statistics and dashboards.
- **EduAI** — performance prediction, IRT item calibration, learning-pattern analysis.
- **EduResearch** — governed dataset discovery, statistics, reproducible reports.
- **EduAPI** — key-based access for external organizations to aggregate data only.

All four share one data platform.

## Documentation

| Document | Purpose |
|----------|---------|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | System layers, services, modules, data flow |
| [DATA_GOVERNANCE.md](docs/DATA_GOVERNANCE.md) | Classification, minimization, anonymization, retention, deletion |
| [SECURITY.md](docs/SECURITY.md) | Threat model, RBAC, secrets, audit |
| [DATA_DICTIONARY.md](docs/DATA_DICTIONARY.md) | Canonical datasets and fields |
| [DATA_CONTRACTS.md](docs/DATA_CONTRACTS.md) | How sources deliver data and how contracts are versioned |
| [ILMILDIZI_DISCOVERY.md](docs/ILMILDIZI_DISCOVERY.md) | Integration discovery plan and open questions |
| [ROADMAP.md](docs/ROADMAP.md) | Phases, exit criteria |
| [BACKLOG.md](docs/BACKLOG.md) | First development backlog |
| [adr/](docs/adr/) | Architecture Decision Records |

## Non-negotiable rules

1. No writes to any source system's production database.
2. No personal identifiers (name, phone, Telegram ID, email, address, credentials) in the
   analytics warehouse.
3. No real personal data in any pipeline until the legal review in
   [DATA_GOVERNANCE.md](docs/DATA_GOVERNANCE.md#7-legal-gate) is signed off.
4. Synthetic data is always labelled as synthetic, in storage, API responses and UI.
5. No hardcoded statistics, fake endpoints or mock auth in shipped code.
6. Selling personal student data is not a business model.
7. No production deployment without explicit approval.
