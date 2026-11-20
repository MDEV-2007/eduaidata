# EduIntelligence

Education Data & AI Infrastructure Platform.

EduIntelligence ingests education data from approved sources, validates it, removes or
aggregates personal data, and turns it into analytics, psychometric insight, research
datasets and ML models. It is an independent product: its own repository, database,
deployment and configuration. IlmIldizi is the first source system, not a dependency.

> IlmIldizi teaches. EduIntelligence turns education data into knowledge, analysis and
> intelligent products.

## Status

**Phase 4 — EduAnalytics** is implemented on synthetic data: overview, subject, topic,
assessment and question analytics with filters, trends and CSV export, served only from
approved, small-cell-suppressed gold (formulas: [docs/ANALYTICS_METRICS.md](docs/ANALYTICS_METRICS.md)).
Phase 2 (data platform) is complete; Phase 3 (IlmIldizi) is blocked on the legal gate.
No real data has been imported.

| Phase | Scope | Status |
|-------|-------|--------|
| 0 | Discovery & architecture | Done (exit decisions open) |
| 1 | Infrastructure foundation | Done |
| 2 | Data platform (synthetic data) | Done |
| 3 | IlmIldizi integration | Blocked on legal/data-contract approval |
| 4 | EduAnalytics | Done on synthetic data, pending review |
| 5 | EduAI | Done on synthetic data, pending review |
| 6 | EduResearch | Done on synthetic data, pending review |
| 7 | EduAPI | Done on synthetic data, pending review |
| 8 | Production hardening | Done; ready for synthetic-data production, real data blocked (see PRODUCTION_READINESS.md) |

See [docs/ROADMAP.md](docs/ROADMAP.md) and [docs/BACKLOG.md](docs/BACKLOG.md).

## Quick start (Windows 11, PowerShell)

EduIntelligence runs locally on a Windows 11 PC; it is never deployed to the IlmIldizi
server. Real-data sync stays off (`EI_EDUEXPORT_REAL_DATA_APPROVED=false`).

Requirements: Docker Desktop (WSL 2 backend), Git, Python 3.12, Node.js 24,
[uv](https://docs.astral.sh/uv/). Install uv once (then open a new terminal):

```powershell
winget install --id astral-sh.uv -e
```

First start:

```powershell
cd C:\EduIntelligence\stack                      # your clone of this repository
Copy-Item .env.example .env                      # then replace every CHANGE_ME in .env
notepad .env                                     # check EI_BACKUP_HOST_DIR / EI_KEYRING_HOST_DIR drive
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 up -Build
docker compose exec api eduintel create-superadmin --email you@example.com --name "Your Name"
```

`scripts\dev.ps1` always uses `docker-compose.yml` + `docker-compose.dev.yml` +
`docker-compose.desktop.yml`, so the API listens on `127.0.0.1:HTTP_PORT` only. Running plain
`docker compose up` with the base file alone publishes it on every interface — avoid that.

| Command | What it does |
|---|---|
| `scripts\dev.ps1 up` (`-Build` to rebuild, `-DryRun` to preview) | start the stack, wait for the API, show status |
| `scripts\dev.ps1 status` | containers, localhost binding, real-data / MFA flags (booleans only) |
| `scripts\dev.ps1 test` (`-Pytest "tests/test_sync.py"`) | API tests on isolated databases (below) |
| `scripts\dev.ps1 demo` / `demo -Source <id>` | list synthetic sources / pull one from the built-in simulator |
| `scripts\dev.ps1 probe` / `probe -Source <id>` | read-only check of the configured source / of the simulator: manifest + one small page per dataset validated in memory, nothing imported |
| `scripts\dev.ps1 down` | stop containers; volumes and data are kept |

Open http://localhost:8080 (port from `HTTP_PORT`). By default the super admin must enroll
TOTP MFA on first login. The desktop app: [docs/DESKTOP_INSTALLATION.md](docs/DESKTOP_INSTALLATION.md).

### API test environment (PowerShell)

```powershell
cd apps\api
uv sync                                          # creates apps\api\.venv (Python 3.12)
cd ..\..
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 test
```

`dev.ps1 test` starts the disposable ClickHouse of `docker-compose.test.yml` on
127.0.0.1:8125 (project `eduintel-test`, data in memory) and the stack's PostgreSQL, then runs
pytest with `EI_TEST_DATABASE_NAME=eduintel_pytest`. The tests drop and recreate only that
database, refuse `eduintel_test` and any ClickHouse holding warehouse data, and refuse a
remote export host. Database credentials are read from `.env` and never printed.

## Quick start (Linux / macOS shell)

```bash
cp .env.example .env            # then replace every CHANGE_ME
docker compose -f docker-compose.yml -f docker-compose.desktop.yml up -d --build   # API on 127.0.0.1 only
docker compose exec api eduintel create-superadmin --email you@example.com --name "Your Name"
```

Open http://localhost:8080 (port from `HTTP_PORT`). The super admin must enroll TOTP MFA
on first login before privileged permissions activate.

Load synthetic data (clearly labelled, never real):

```bash
cd apps/api && uv run eduintel generate-synthetic --out ../../var/synthetic --learners 400
```

Then in the dashboard: Sources → register a source of type *Synthetic* → submit the two
contracts from `data/contracts/synthetic/` and approve them → paste `labels.json` into
the source's labels box → Ingestion → upload the files → Datasets → approve the
`assessment_analytics` gold version → Analytics.

API tests use PostgreSQL from `docker-compose.dev.yml` (database `eduintel_pytest`, dropped and
recreated) and a disposable ClickHouse from `docker-compose.test.yml` on 127.0.0.1:8125. They
write to and delete from the warehouse databases, so they refuse any ClickHouse that already
holds warehouse data without the test marker; never point them at the stack's ClickHouse.

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d postgres
docker compose -p eduintel-test -f docker-compose.test.yml up -d --wait   # -p is required
cd apps/api && uv sync && EI_TEST_DATABASE_URL=postgresql+asyncpg://USER:PASS@127.0.0.1:5442/eduintel uv run pytest
docker compose -p eduintel-test -f docker-compose.test.yml down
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
| [ANALYTICS_METRICS.md](docs/ANALYTICS_METRICS.md) | Every analytics metric's formula and source |
| [ML_STRATEGY.md](docs/ML_STRATEGY.md) | EduAI principles, lifecycle, models, evaluation |
| [RESEARCH.md](docs/RESEARCH.md) | Research workspace, statistical tools, exports governance |
| [API.md](docs/API.md) | External EduAPI v1: keys, scopes, limits, disclosure control |
| [DEPLOYMENT.md](docs/DEPLOYMENT.md) | Production install, updates, rollback |
| [OPERATIONS.md](docs/OPERATIONS.md) | Monitoring, alerts, runbook, routine tasks |
| [BACKUP_RESTORE.md](docs/BACKUP_RESTORE.md) | Encrypted backups, restore drill, disaster recovery |
| [PERFORMANCE.md](docs/PERFORMANCE.md) | Load and pipeline throughput baselines |
| [SECURITY_AUDIT.md](docs/SECURITY_AUDIT.md) | Phase 8 audit results and accepted risks |
| [PRODUCTION_READINESS.md](docs/PRODUCTION_READINESS.md) | Go/no-go review |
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
