# EduIntelligence Desktop — Architecture (Phase 0)

Status: proposal, 2026-11-20. Based on repository state `main` @ `e0b4554`.
Scope: turn the existing local Docker Compose platform into a Windows desktop application
(Electron + Next.js) with an independent background worker and a persistent two-day
synchronization schedule. No production data is synchronized; approval gates stay closed.

Related documents (not repeated here): `ARCHITECTURE.md`, `SYNC_ENGINE.md`,
`ML_STRATEGY.md`, `BACKUP_STRATEGY.md`, `DATA_GOVERNANCE.md`, `SECURITY.md`, ADR 0009–0012.

---

## 1. Current architecture (as found)

### 1.1 Runtime

Everything runs as Docker Compose services on Windows 11 (Docker Desktop / WSL2):

| Service | Role | Notes |
|---|---|---|
| `postgres` 16 | operational DB (identity, sources, contracts, jobs, sync cursors, ML registry) | dev port `127.0.0.1:5442` |
| `clickhouse` 24.8 | warehouse (bronze/silver/gold, `ei_gold.*`) | dev port `127.0.0.1:8124`; **no native Windows build** |
| `redis` 7 | arq job queue (IDs only; PG holds job state, ADR 0010) | no persistence |
| `objectstore` SeaweedFS | S3: raw uploads, model artifacts (ADR 0011) | `EI_OBJECT_STORE=local` also supported |
| `migrate` | `alembic upgrade head && eduintel migrate-clickhouse` | one-shot |
| `api` | FastAPI (`eduintel.main:create_app`), `/health`, `/ready`, `/api/v1/*` | cookie JWT auth, RBAC, MFA |
| `worker` | `arq eduintel.worker.WorkerSettings` | imports, training, crons |
| `backup` | `eduintel backup scheduler` (catch-up loop, 15 min) | SQLite registry, Telegram archival |
| `dashboard` | Next.js 16 `output: "standalone"` (`next start`) | |
| `nginx` | front door, `${HTTP_PORT:-8080}:80` | **binds all interfaces** (see §6) |
| `prometheus`, `grafana` | metrics | bound to `127.0.0.1` |

All app services use `restart: unless-stopped`.

### 1.2 Python backend (`apps/api`)

- Python 3.12 (`>=3.12,<3.13`), **uv** (`uv.lock`), hatchling, package `eduintel`.
- Framework: FastAPI + SQLAlchemy 2 async (asyncpg) + Alembic (8 migrations, last `0008_sync_states`),
  clickhouse-connect, polars, numpy/scipy/scikit-learn/joblib, arq, minio, cryptography, zstandard.
- Entrypoints: `eduintel.main:create_app` (API), `eduintel.worker.WorkerSettings` (arq),
  `eduintel.cli:main` (CLI: `migrate-clickhouse`, `create-superadmin`, `backup …` incl. `scheduler`,
  `sync run|reset|demo`, `generate-synthetic`, `metrics-doc`, artifact backup/restore).
- Quality gates (CI `ci.yml`): ruff, mypy strict, import-linter (core ↛ modules), pytest
  (27 test modules, ClickHouse-marked tests), pip-audit, gitleaks, npm lint/build/tsc/audit, docker builds.

### 1.3 Synchronization (reuse as-is)

- `modules/sync/engine.py::sync_source` — pull engine over the eduexport contract; checkpointed:
  `SyncState.cursor` advances only after the batch imported successfully (`pending_cursor`,
  `pending_job_id`); change feed requires contract ≥ 1.4.0; unknown contract = source error;
  deletions/invalidations; `reset_source_sync` (explicit, CLI only).
- Gates already enforced in code: refuses non-synthetic sources unless
  `EI_EDUEXPORT_REAL_DATA_APPROVED=true`; refuses unless every record dataset has an **active**
  data contract (a real source's contract cannot activate while `legal_basis` is pending).
- `modules/sync/runner.py::run_configured` — wires `EI_EDUEXPORT_*` settings to the engine.
- `modules/sync/simulator.py` — synthetic eduexport source (`eduintel sync demo`).
- Scheduling today: arq `cron(sync_eduexport, hour=range(0,24,interval_hours), minute=30, unique=True)`.
  This is **wall-clock**: a run missed while the PC is off is not recovered, there is no
  persisted "next run", no run history, and failures are only logged.

### 1.4 Persistent state that already exists

| State | Store |
|---|---|
| Sync cursors, `last_run_at`, `last_success_at`, `last_error`, `records_synced` per (source, dataset) | PG `sync_states` |
| Import jobs (status, timings, reject counts, lineage) | PG `import_jobs` |
| ML model versions (training/approval/deployment status, metrics, artifact key + sha256) | PG `model_versions` (+ item calibrations) |
| Backups (kind, status, verification, archival) | SQLite registry in backup volume + `status.json` |
| Cross-process coordination | PG advisory locks (`core/locks.py`, `BACKUP_LOCK`) |

Missing: generic job-run history (sync/scheduled jobs), scheduler state (enabled, interval,
next run), worker heartbeat, a queryable event log for the UI.

### 1.5 ML and analytics (reuse as-is)

- ML tasks (`ModelTask`): `performance_prediction` (scikit-learn pipeline, joblib artifact) and
  `question_calibration` (Rasch 1PL, MML/EM, `modules/ml/irt.py`). Training runs in the worker
  (`train_model_task`), deferred while a backup holds `BACKUP_LOCK`. Artifacts live in the object
  store and are loaded **per request** with checksum verification — already on-demand, nothing is
  loaded at startup. Human review → deploy workflow exists.
- Analytics: `modules/analytics` (ClickHouse gold metrics, min cell size), `modules/semantic`
  (metric registry), `modules/assistant` (deterministic, no LLM), `modules/research` (`stats.py`,
  workspaces, exports), ingestion validation/reject ratios (data quality), operations/storage.

### 1.6 Logging and errors

- `core/logging.py`: JSON logs with redaction (secret keys, bearer tokens, emails, phones).
- `core/errors.py`: typed `AppError` hierarchy → JSON error envelope `{error:{code,message}}`.
- Sentry optional, Prometheus metrics (`/metrics`, worker `:9101`).

### 1.7 Frontend (`apps/dashboard`)

- Next.js 16.4 App Router, React 19, TanStack Query, ECharts, Tailwind 4. 29/32 `.tsx` files are
  client components; no `cookies()`, `headers()`, server actions or API routes.
- Server-dependent config: `output: "standalone"`, `rewrites` (`/api/*` → API, dev only),
  `headers()` (CSP etc.), `cacheComponents`.
- Dynamic segments read via `useParams` (`imports/[id]`, `ml/[id]`, `research/[id]`,
  `analytics/subjects/[id]`).
- Auth: httpOnly SameSite=Strict cookies, same-origin fetch to `/api/v1/*`, refresh on 401.
- Existing pages already cover: analytics (subjects/topics/questions/assessments/assistant),
  imports, datasets, sources, ML (list/detail), research, audit, users, organizations, API keys,
  operations/storage.

### 1.8 Environment on this machine (observed 2026-11-20)

Python 3.12.10, Node 24.16, npm 12, Docker 29.5 (engine returned HTTP 500 at inspection time —
Docker Desktop not healthy), `uv` not on Git Bash PATH. Docker disk image on `D:`.

---

## 2. Conflicts with the requested architecture

| # | Request | Finding | Resolution |
|---|---|---|---|
| C1 | Python worker as a native Windows executable (PyInstaller / embedded Python) | Worker depends on Redis (arq), PG `pg_dump`/`psql` binaries (backup), SeaweedFS/S3, ClickHouse. **ClickHouse has no native Windows server**; Redis has no supported Windows build. A native worker would still need Docker/WSL for the data plane. | Keep the worker **as the existing container image**. "Packaged runtime" = the pinned Docker images + Compose project. No PyInstaller. |
| C2 | Task Scheduler starts the worker | Worker lifetime is owned by Docker (`restart: unless-stopped`). | Task Scheduler runs a small, fixed-function **stack launcher** at logon/wake that ensures Docker Desktop is up and runs `docker compose up -d` for the EI project only. |
| C3 | Electron renders local assets, no Next.js server | Dashboard uses `standalone`, `rewrites`, `headers()`, and 4 dynamic `[id]` routes. | Add a second build target (`EI_DESKTOP_EXPORT=1` → `output: "export"`, no rewrites/headers). Move the 4 `[id]` pages to `?id=` query routes (shared component, old routes kept for the web build). CSP/headers move to Electron. No feature removed. |
| C4 | New IPC / localhost API for Electron↔worker | A complete authenticated localhost API already exists (cookie JWT, RBAC, MFA, audit, typed errors). | Reuse it. Add only `/api/v1/desktop/*` endpoints. Electron main is a same-origin proxy; renderer never sees secrets. |
| C5 | Two-day schedule with missed-run recovery | arq cron is wall-clock (§1.3). | Replace the sync cron with a **catch-up tick** (pattern already proven in `backup/scheduler.py`) driven by persisted PG state. |
| C6 | Installer must not require dev environments | Docker Desktop is a runtime prerequisite (not a dev tool), but it is large and licensed (free for personal/small business). | Installer checks/guides Docker Desktop + WSL2; documents licensing. Bundling a private WSL distro is a possible later replacement, out of scope now. |

---

## 3. Proposed architecture

```
 Windows logon / resume
        │  Task Scheduler: "EduIntelligence Stack" (user, at logon + on event 1 resume)
        ▼
 EduIntelligence.exe --ensure-stack   (headless, exits)
        │  execFile docker [fixed args]  — wait for Docker engine (bounded), compose up -d
        ▼
 ┌────────────────────── Docker Compose project "eduintel" ───────────────────────┐
 │ postgres  clickhouse  redis  objectstore  migrate                              │
 │ api (FastAPI, 127.0.0.1 only)                                                   │
 │ worker (arq) ── import/train functions                                          │
 │            └── NEW scheduler_tick cron (every 10 min, run_at_startup)           │
 │                 PG advisory lock SYNC_SCHEDULER_LOCK → due? → gate? → sync_source│
 │ backup (unchanged)                                                              │
 └─────────────────────────────────────────────────────────────────────────────────┘
        ▲  http://127.0.0.1:<HTTP_PORT>/api/v1/*   (same API the web dashboard uses)
        │
 Electron main (EduIntelligence.exe)
   • local loopback server 127.0.0.1:<random>: serves static export + reverse-proxies /api
   • CSP + navigation lock, tray, window lifecycle, settings (electron-store-free JSON in %APPDATA%)
   • allowlisted IPC: stack status/start/stop (fixed docker verbs), open logs folder, app info
        ▲ contextBridge (window.eiDesktop, minimal)
 Renderer (Next.js static export, existing pages + new desktop pages)
```

Closing the window hides to tray (configurable). Quitting the UI never stops containers.
"Stop worker" / "Stop stack" are explicit tray/Settings actions with confirmation.

### 3.1 Components to reuse

`sync_source`, `run_configured`, simulator, `SyncState` cursors; ingestion pipeline and
`import_jobs`; ML service/training/registry; analytics/semantic/assistant/research modules;
`core/logging` redaction; `core/errors`; advisory-lock helpers; backup scheduler and status;
auth/RBAC/MFA/audit; existing dashboard pages and API client (`lib/api.ts`).

### 3.2 Components to add

| Component | Location | Purpose |
|---|---|---|
| Alembic `0009_desktop_jobs` | `apps/api/migrations` | `job_runs`, `job_events`, `scheduler_state`, `worker_heartbeats` (additive only) |
| `modules/jobs` | `apps/api/src/eduintel/modules/jobs` | job-run recording, interrupted-run recovery, event log |
| `modules/scheduler` | `…/modules/scheduler` | due calculation, gate evaluation, tick |
| `modules/desktop` router | `…/modules/desktop` | status, gate, scheduler settings, job history, events, system info |
| Worker hooks | `worker.py` | heartbeat, startup recovery, `scheduler_tick` cron, manual run function |
| Desktop app | `apps/desktop` (new) | Electron main/preload, launcher, tray, electron-builder config |
| Desktop pages | `apps/dashboard/src/app/(desktop)` | Overview, Data Center, Sync, ML Studio, System, Logs, Settings |
| Compose override | `docker-compose.desktop.yml` | loopback-only nginx port, resource limits, no grafana/prometheus by default |

### 3.3 New tables (minimum)

- `scheduler_state` (one row per job kind, e.g. `eduexport_sync`): `enabled`, `paused`,
  `interval_hours` (default 48, 1–168), `last_success_at`, `next_run_at`, `last_run_id`,
  `consecutive_failures`, `updated_by`, `updated_at`.
- `job_runs`: `id`, `kind`, `trigger` (`schedule|manual|recovery`), `status`
  (`queued|running|succeeded|failed|skipped|blocked|interrupted`), `requested_by`, `started_at`,
  `finished_at`, `attempt`, `error_code`, `error_message` (redacted, ≤500), `result` JSONB,
  `heartbeat_at`. Partial unique index: one `running|queued` row per `kind` → duplicate prevention
  even across worker restarts.
- `job_events`: `id`, `run_id` nullable, `ts`, `level`, `component`, `event`, `details` JSONB
  (redacted, bounded). Retention prune by worker cron (default 30 days).
- `worker_heartbeats`: `worker_id`, `hostname`, `version`, `started_at`, `last_seen_at`,
  `active_jobs`.

No changes to attempt, answer, score or question data; `sync_states` is read, never rewritten
by the scheduler.

### 3.4 Scheduler semantics

- `next_run_at = last_success_at + interval` (first run: `now` only if enabled; it is **disabled
  by default**). Stored in UTC, rendered in Windows local time by the UI.
- Tick (every 10 min + at worker startup): take `pg_try_advisory_lock(SYNC_SCHEDULER_LOCK)`;
  mark stale `running` runs (heartbeat older than 15 min) `interrupted`; if enabled, not paused,
  `now ≥ next_run_at`, no backup running → evaluate gate → create run → `run_configured`.
- Gate (evaluated before any network call; result recorded as `blocked` with reasons):
  source configured; source active; synthetic **or** `EI_EDUEXPORT_REAL_DATA_APPROVED`;
  all record datasets have active contracts. The engine re-checks these itself (defense in depth).
- Failure: run `failed`, `next_run_at = now + backoff` (30 min → 2 h → 6 h, cap; `last_success_at`
  unchanged); cursors are untouched because the engine only commits after successful import.
- Changing the interval recomputes `next_run_at` from `last_success_at`; it never touches cursors.
- Manual run: same path with `trigger=manual`, same gate, same lock.
- Old `sync_eduexport` cron is removed (replaced, not duplicated).

### 3.5 Electron security

- `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, `webSecurity: true`.
- Renderer origin: `http://127.0.0.1:<random port>` served by main; only static files from the
  packaged `out/` directory plus a reverse proxy for `/api/*` to the loopback API. Same-origin
  keeps the existing SameSite=Strict cookie model; `127.0.0.1` is a secure context.
- CSP set by the loopback server (same policy as `next.config.ts`; `'unsafe-inline'` scripts
  required by Next bootstrap — documented risk).
- `will-navigate` / `setWindowOpenHandler`: deny everything not on the app origin; external links
  only via `shell.openExternal` for an allowlist (none initially).
- Preload exposes `window.eiDesktop` with ~8 typed functions; each IPC channel is allowlisted and
  payloads are validated (zod-free hand validation, no new dependency unless justified).
  No `ipcRenderer`, no fs, no shell, no SQL.
- Docker control: `execFile("docker", [fixed args])`, project name and compose files fixed at
  install time; verbs limited to `ps`, `up -d`, `stop worker`, `start worker`.
- Backend secrets stay in `.env` (ACL'd to the user) — Electron never reads them. Login uses the
  existing account + MFA. Optional "remember device" via `safeStorage` is deferred.

### 3.6 Next.js integration

Two builds of one codebase:

- web (unchanged): `output: "standalone"`, rewrites, headers.
- desktop: `EI_DESKTOP_EXPORT=1 next build` → `output: "export"`, `images.unoptimized`, no
  rewrites/headers/`cacheComponents` if incompatible with export (verified in Phase 4).

Dynamic routes become query routes in the desktop build (`/ml/view?id=…`); the page body is a
shared component so the web build keeps `/ml/[id]`.

---

## 4. Dependencies

New (desktop only): `electron`, `electron-builder` (NSIS installer, per-user), TypeScript build via
`tsc` (no bundler for main/preload). Renderer adds nothing new; shadcn/ui and Lucide are optional
and added only per component when used (Lucide likely, shadcn copy-in components).
Python: none new (psutil is **not** needed: system metrics come from Docker stats + the host via
Electron `os`/`process.getSystemMemoryInfo`; container metrics via `docker stats --no-stream`).

## 5. Packaging decision

| Option | Size | Verdict |
|---|---|---|
| PyInstaller worker | estimated 400–600 MB (numpy/scipy/sklearn/polars), still needs CH/Redis via Docker | rejected (C1) |
| Embedded Python | same deps, plus native wheels on Windows (uvloop absent), pg_dump needed | rejected (C1) |
| **Docker images + Electron NSIS installer** | Electron ~90 MB; images built locally or pulled from a private registry later | **chosen** |

Model artifacts stay in the object store volume (not bundled). Databases live in Docker named
volumes on the user's Docker disk (D:); installer/uninstaller never removes volumes, `.env`,
keyring or backup directories. Uninstall removes the app and the scheduled task only; a separate,
documented, confirmed action is needed to remove data.

Updates (revised in Phase 6): a new app version never builds or pulls images. The services are
updated by hand (`backup run`, `git pull`, `up -d --build`); the `migrate` service applies additive
migrations (existing behavior). Worker restarts mid-job are recovered as `interrupted` runs and the
next tick retries. See [DESKTOP_OPERATIONS.md §4](DESKTOP_OPERATIONS.md#4-updating).

## 6. Security boundaries and findings

1. **nginx publishes `${HTTP_PORT}` on all interfaces** — on a laptop this exposes the API to the
   LAN. Desktop override must bind `127.0.0.1:${HTTP_PORT}:80`. (Fix in Phase 1, compose only.)
2. Local `.env` has `EI_EDUEXPORT_URL` pointing at the production host with a key set; the real-data
   guard refused every run. Recommendation (owner action): clear `EI_EDUEXPORT_*` locally until
   authorized. The scheduler ships disabled and the gate blocks regardless.
3. Renderer ↔ main: allowlisted IPC only. Main ↔ API: loopback HTTP, user's session cookie.
   Main ↔ Docker: fixed argv, no shell.
4. Logs shown in UI come from `job_events` (already-redacted structured fields), never raw container
   stdout.
5. `'unsafe-inline'` scripts in CSP (Next bootstrap). Mitigated by no remote content and a
   navigation lock; hash-based CSP evaluated in Phase 4.

## 7. Performance risks

- Docker Desktop/WSL2 memory: compose already has per-service CPU/memory limits (`EI_*_MEMORY/CPUS`);
  desktop override lowers idle defaults and drops prometheus/grafana.
- ClickHouse idle RAM (~300–500 MB); keep `EI_CLICKHOUSE_MEMORY` cap.
- Renderer: TanStack Query polling only on visible pages, ≥ 15 s intervals, paused when hidden;
  tray status poll 60 s.
- Worker: `worker_max_jobs` default 4 → desktop default 2; training already deferred during backups.
- ML: artifacts loaded per request (no resident models), so no unload logic is needed.

## 8. Implementation phases

| Phase | Deliverable | Main files |
|---|---|---|
| 1 Worker foundation | migration 0009, `modules/jobs`, heartbeat, interrupted-run recovery, single-scheduler lock, graceful shutdown hook, `/api/v1/desktop/status` + `/events`, loopback compose override | `migrations/versions/0009_desktop_jobs.py`, `modules/jobs/*`, `modules/desktop/*`, `worker.py`, `core/locks.py`, `docker-compose.desktop.yml`, tests |
| 2 Scheduler | `modules/scheduler`, tick cron replacing `sync_eduexport`, gate evaluation, backoff, settings + manual run endpoints | `modules/scheduler/*`, `worker.py`, desktop router, tests |
| 3 Electron foundation | `apps/desktop`: main, preload, loopback server/proxy, CSP, nav lock, tray, settings | `apps/desktop/src/*` |
| 4 Desktop UI | static export target, desktop pages wired to real endpoints | `apps/dashboard/*` |
| 5 Integration | progress (poll job runs), reconnection, error states | desktop + dashboard |
| 6 Windows integration | `--ensure-stack` launcher, Task Scheduler XML, NSIS installer/uninstaller | `apps/desktop/build/*` |
| 7 Validation | clean Windows VM install, docs: INSTALLATION, USER_GUIDE, OPERATIONS, SECURITY | `docs/DESKTOP_*.md` |

---

## 9. Phase 1 plan (concrete)

Intent: give the existing worker a durable identity and job history the desktop can read,
without changing sync/ML behavior. No scheduler logic yet (Phase 2).

Files:

- create `apps/api/migrations/versions/0009_desktop_jobs.py` — 4 tables (§3.3), additive, downgrade drops only them.
- create `apps/api/src/eduintel/modules/jobs/{models,service}.py` — `start_run`, `finish_run`,
  `heartbeat_run`, `record_event` (redacts via `core.logging.redact`), `recover_interrupted`,
  `prune_events`.
- create `apps/api/src/eduintel/modules/desktop/{router,service}.py` — `GET /api/v1/desktop/status`
  (PG/CH/Redis/object store reachability, worker heartbeat age, sync states summary, backup
  status, ML version counts, last error), `GET /api/v1/desktop/events` (filter level/component/run,
  paginated), `GET /api/v1/desktop/jobs`. Super-admin only, audited reads where existing pattern requires.
- modify `worker.py` — startup: register heartbeat row, `recover_interrupted`; cron: heartbeat 60 s,
  prune events daily; shutdown: mark own running runs `interrupted`, final heartbeat; wrap existing
  `sync_eduexport` to record a `job_run` (behavior unchanged otherwise).
- modify `core/locks.py` — add `SYNC_SCHEDULER_LOCK` constant + `try_lock` helper (used in Phase 2).
- modify `main.py`, `models.py` — register router/models.
- create `docker-compose.desktop.yml` — nginx `127.0.0.1:` binding, `stop_grace_period: 60s` for
  worker, desktop resource defaults.
- tests: `tests/test_jobs.py`, `tests/test_desktop_api.py` (synthetic only): duplicate running-run
  prevention, interrupted recovery, heartbeat staleness, redaction of event details, RBAC
  (non-admin 403), migration up/down on test PG.

Risks: migration on the user's existing local DB (additive only; run `backup run` first);
arq shutdown hook timing vs Docker stop timeout (grace period set); event-table growth (prune).

Out of scope for Phase 1: scheduler, Electron, UI, installer, any change to `.env` gate values.

---

## 10. Phase 1 status (2026-11-20, branch `feat/desktop-worker-foundation`)

Implemented:

- Migration `0009` (additive): `job_runs` (partial unique index: one queued/running run per kind),
  `job_events`, `scheduler_state` (created now, used in Phase 2, `enabled=false` default),
  `worker_heartbeats`.
- `modules/jobs/service.py`: `start_run`/`finish_run` (idempotent, final statuses only),
  `tracked_run` (succeeded / failed / interrupted on cancellation, 60 s run heartbeat),
  `recover_stale_runs` (15 min), `interrupt_worker_runs`, `record_event` (redacted, ≤ 4000 chars),
  `prune_events` (30 days), `worker_beat`/`worker_stopped`.
- Worker: per-process identity and heartbeat loop (not an arq cron, because unique crons run on
  one worker only), stale-run recovery on start and every beat, interrupted-run bookkeeping on
  shutdown, daily event prune, existing `sync_eduexport` recorded as `eduexport_sync` runs (gates
  and behavior unchanged).
- API (platform admin, read-only): `GET /api/v1/desktop/status`, `/jobs`, `/events`
  (level/component/run/escaped text search, keyset paging).
- `docker-compose.desktop.yml`: nginx on `127.0.0.1` only (`!override`), worker
  `stop_grace_period: 60s`, `EI_WORKER_MAX_JOBS` default 2.

Deviation from §9: `SYNC_SCHEDULER_LOCK` is not added yet (unused until Phase 2).
Known limit: `/status` does not check the object store; host disk/CPU come from Electron (Phase 3+).

## 11. Phase 2 status (2026-11-20, same branch)

Implemented (`modules/scheduler/service.py`):

- `tick` (worker cron every 10 min + at startup, `unique`, 6 h timeout) replaces the
  wall-clock `sync_eduexport` cron. Order: scheduler advisory lock (`SCHEDULER_LOCK`) →
  stale-run recovery → enabled / paused / due check → backup running? (`deferred`) → gate →
  tracked run → schedule update. Outcomes: `locked|disabled|paused|not_due|deferred|blocked|busy|ran`.
- Due time is persisted: success sets `next_run_at = finish + interval_hours` (default 48);
  failure backs off 30 min → 2 h → 6 h without moving `last_success_at`; a blocked scheduled
  attempt is recorded and re-checked after one interval. One catch-up run after downtime,
  not one per missed interval.
- Gate (`evaluate_gate`, before any network call): source configured, valid, present, active;
  synthetic or `EI_EDUEXPORT_REAL_DATA_APPROVED`; active contracts for every record dataset.
  Reasons are machine-readable (`source_not_configured`, `real_data_not_approved`,
  `no_active_contract:<dataset>`, …). The engine keeps its own checks.
- Settings changes (`update_settings`) touch only the schedule row; cursors and
  `last_success_at` are never modified. Interval change recomputes `next_run_at` from the
  last success.
- Manual run: API creates a `queued` run (unique per kind) and enqueues `run_scheduled`; the
  worker claims it (`queued → running`), applies the same gate, and records the result. Queued
  runs never picked up are recovered as `interrupted` after 15 min.
- API: `GET /api/v1/desktop/scheduler` (platform admin; state + gate),
  `PATCH /api/v1/desktop/scheduler/{kind}` and `POST /api/v1/desktop/scheduler/{kind}/run`
  (super admin, audited; blocked → 409 `sync_blocked`, duplicate → 409 `job_already_running`).
- `EI_EDUEXPORT_INTERVAL_HOURS` is no longer used (kept so existing `.env` files validate).

Timezone: all times are stored and returned in UTC; the desktop UI renders Windows local time.
Tests: `tests/test_scheduler.py` (synthetic source, fake runner, no network).

## 12. Phase 3 status (2026-11-20, same branch)

`apps/desktop` (Electron 45, TypeScript 7, no runtime dependencies besides Electron):

- `src/server.ts` — loopback server on `127.0.0.1:<random>`: static UI (traversal-safe, no
  listing), `/api/*`-only reverse proxy to `http://127.0.0.1:<apiPort>` (hop-by-hop headers
  dropped, 60 s timeout, JSON 502 `backend_unavailable`), Host-header check (421 otherwise),
  CSP + security headers on every response.
- `src/main.ts` — single-instance lock, hardened window (`src/security.ts`), deny-all
  permission handlers, navigation/redirect/new-window/webview blocking, close-to-tray,
  Windows `session-end` handling, tray (worker state from `docker compose ps`, start/stop
  with native confirmation, "Quit … (worker keeps running)").
- `src/ipc.ts` + `src/preload.ts` — 7 allow-listed channels (`app:info`, `settings:get|set`,
  `stack:status`, `worker:start|stop`, `host:metrics`), sender-origin check on every call,
  strict payload validation. `stackDir` and `apiPort` are not writable from the renderer.
- `src/docker.ts` — `execFile("docker", fixed args)`, project `eduintel`, compose files
  `docker-compose.yml` + `docker-compose.desktop.yml`; verbs `ps`, `start worker`, `stop worker`.
- `src/metrics.ts` — CPU (sample delta), RAM, disk of the app-data drive, uptime.
- `static/` — foundation page shown until the dashboard desktop build exists (Phase 4); live
  values only.

UI directory order: packaged `resources/ui` → `apps/dashboard/out` → `apps/desktop/static`.
Stack folder: settings (`%APPDATA%/EduIntelligence/settings.json`), else the repository root
when running from source.

Commands (from `apps/desktop`): `npm install` (npm ≥ 11 skips dependency install scripts;
the package's own `postinstall` downloads the Electron binary), `npm test` (unit tests),
`npm run self-test` (starts Electron hidden and verifies context isolation, no Node.js in the
page, sandboxed renderer process, blocked navigation, CSP, frozen API, rejected privileged
settings; exit code 0/1), `npm start`.

Open for later phases: tray item "Open synchronization" (needs the Phase 4 route); cookie
behaviour of the existing `Secure` auth cookies over `http://127.0.0.1` is verified in Phase 5.

## 13. Phase 4 status (2026-11-20, same branch)

Desktop build of the dashboard (`apps/dashboard`, `npm run build:desktop` → `out/`):

- `next.config.ts`: desktop build = `output: "export"`, `trailingSlash`, no rewrites/headers
  (the Electron loopback server proxies `/api` and sets CSP). Web build unchanged.
- Dynamic pages renamed `[id]/page.web.tsx` (`pageExtensions` includes `web.tsx` only for the
  web build); desktop uses `…/view/?id=` routes that re-export the same component.
  `lib/routes.ts`: `detailHref`, `useRouteId`, `IS_DESKTOP`.
- Workstation pages under `/desktop/` (route group `(desktop)`, dark shell, Lucide icons):
  Overview, Data Center, Synchronization, ML Studio, Analytics, System Monitor, Logs,
  Settings. Every figure comes from the API or the Electron bridge (`lib/desktop.ts`); no
  placeholder data. Polling: 15 s (host metrics 5 s), paused while the window is hidden.
- Existing console pages stay available ("Platform console" / "← Workstation" links).
- New read endpoint `GET /api/v1/desktop/sync-states` (per-dataset checkpoint, 12-character
  cursor preview, active contract version); `/status` adds object-store kind and event
  retention.
- Electron opens `/desktop/` when the export is installed; tray adds "Open synchronization".
- Loopback server maps Next.js segment-prefetch names (`__next.<a>.<b>.__PAGE__.txt`) to the
  exported folders (`__next.<a>/<b>/__PAGE__.txt`).

Verified 2026-11-20 against a throwaway API on the test database (synthetic data): login over
`http://127.0.0.1` with `Secure` + `SameSite=Strict` cookies works in Chromium; all eight pages
render with live values; enabling the scheduler and a blocked manual run work end to end;
no console errors after the prefetch fix; Electron self-test passes with the workstation UI.

Known limits: platform console pages keep the light theme; the Analytics page links to the
existing analytics instead of re-implementing them (by design).

## 14. Phase 5 status (2026-11-20, same branch)

Worker integration: live job progress, reconnection and error states.

- **Progress.** `sync_source(..., progress=)` reports `sync.step.started`,
  `sync.batch` (after each committed batch), `sync.step.finished` and `sync.step.failed`.
  Details hold step names and counts only, never record contents. A failing reporter is
  logged and ignored; it cannot affect the sync. The scheduler passes a reporter that
  stores these as `job_events` on the run (`warning` level for failed steps), so progress
  survives restarts and needs no new table.
- **Run detail.** `GET /api/v1/desktop/jobs/{id}` (AUDIT_READ) returns the run, its events
  (oldest first, newest 500) and the step list derived from them. A step still running
  when the run has ended is reported as `stopped`.
- **UI polling.** The status, job list and run detail poll every 2 s while a run is queued or
  running, and every 15 s otherwise. Synchronization has a *Run progress* panel. It follows
  the active or newest run, or a run picked from the history, and shows steps, records,
  batches, durations, errors and events. Overview shows the current step.
- **Error states.**
  - A queued run while the worker is not running.
  - No heartbeat for 3 minutes, with an explanation of the automatic recovery.
  - A run blocked by the gate, with its reasons.
  - Redis, ClickHouse or PostgreSQL unhealthy, shown as a banner on every page.
- **Reconnection.** A 502/503/504 answer or a failed `fetch` counts as "unreachable". Other
  answers (403, 409, 500) are shown as errors.
  - While the API is unreachable, a single loop re-checks it every 2 s for the first 30 s,
    then every 5 s up to 2 min, then every 15 s. "Retry now" checks at once.
  - Once the API answers again, all queries are refreshed.
  - The likely cause comes from the Docker stack seen through the bridge: Docker not
    running, stack folder not configured, stack not started, or the postgres, api or nginx
    container stopped, starting or unhealthy.
  - Before sign-in data exists, a full connection screen replaces the workstation. Later
    outages show a banner and keep the last values, with their time.
  - A 401 after reconnecting re-checks the session; if the session has ended, the user is
    sent to sign-in.

Verified 2026-11-20 against a throwaway API on the test database (synthetic run and events):
live step progress; banner, countdown and diagnosis while the API was stopped; automatic
recovery without reload, including a run created during the outage; the connection screen
at startup recovering by itself. A bug found in that check is fixed: the screen fell back to
"Loading" on each retry.

## 15. Phase 6 status (2026-11-20, same branch)

Windows integration. Installation steps for operators: [DESKTOP_INSTALLATION.md](DESKTOP_INSTALLATION.md).

- **`--ensure-stack`** (`src/ensure.ts`) runs without a window, tray or single-instance lock.
  - It waits up to 5 minutes for Docker, runs `docker compose -p eduintel -f … up -d --no-build --no-recreate`,
    then waits up to 3 minutes until FastAPI answers through nginx (`GET /api/v1/auth/me` returns 401).
  - Exit codes: 0 ok, 2 stack not configured, 3 Docker unavailable, 4 compose failed, 5 API not answering.
  - It never builds images or recreates containers. It therefore never introduces new code or migrations,
    and never touches volumes.
  - Log: `%APPDATA%\EduIntelligence\logs\ensure-stack.log`, with one rotation at 1 MiB.
- **Scheduled task** (`src/windows.ts`): `\EduIntelligence\EnsureStack`.
  - Runs per user with `InteractiveToken` and `LeastPrivilege`.
  - Triggers: at sign-in (after a 1-minute delay) and every 6 hours. `StartWhenAvailable` is on, `IgnoreNew` prevents
    overlapping runs, and the time limit is 30 minutes.
  - The XML is generated with escaped paths and written as UTF-16 to a temporary folder, then registered with
    `schtasks.exe /Create /XML … /F`. `execFile` is used, never a shell.
- **New IPC channels** (11 in total; preload mirror tested):
  - `stack:ensure` and `autostart:set(true)` each show a native confirmation dialog.
  - `stack:choose` opens a native folder dialog and accepts the folder only if it contains both compose files.
    It reads only `HTTP_PORT` from that folder's `.env`, and relaunches the app if the port changed.
  - `autostart:get`.
- **UI**:
  - Settings has a *Background services* panel: stack folder, automatic start, Start services, Choose folder.
  - The connection screen offers the same two actions.
  - The tray has *Start services…*.
- **Installer**: electron-builder 26 NSIS, per user, no elevation, installation folder selectable.
  - The UI export ships as `resources/ui`. `npm run dist` refuses to build without it (`scripts/check-ui.mjs`).
  - Uninstalling deletes the scheduled task unless the uninstall is part of an update (`build/installer.nsh`).
    It keeps `%APPDATA%\EduIntelligence`, the stack folder and every Docker volume.
- **Not done yet**:
  - The installer is not code-signed.
  - electron-builder brings moderate, build-time-only `minimatch` advisories; CI audits at `high`.

Verified 2026-11-20:
- 32 desktop tests pass. They cover the task XML, argument quoting, the `ensureStack` flows and the
  `HTTP_PORT` parser.
- `npm run dist` builds `EduIntelligence-Setup-0.1.0.exe`.
- The packaged app passes `--self-test` (11-function API, sandbox, CSP).
- The packaged `--ensure-stack` exits 2 with a log entry when no stack is configured.
- The generated task XML parses as UTF-16 XML.

Not exercised here, because each changes this PC: registering the real scheduled task, running the
installer and uninstaller, and `compose up` against the local stack. That is Phase 7 on a clean Windows
machine.

## 16. Phase 7 status (2026-11-20, same branch)

- Docs: [DESKTOP_INSTALLATION.md](DESKTOP_INSTALLATION.md), [DESKTOP_USER_GUIDE.md](DESKTOP_USER_GUIDE.md),
  [DESKTOP_OPERATIONS.md](DESKTOP_OPERATIONS.md) (exit codes, troubleshooting, updating, release
  validation, removal), [DESKTOP_SECURITY.md](DESKTOP_SECURITY.md) (boundaries, bridge functions,
  network exposure, real-data gate, Windows integration).
- `apps/desktop/scripts/validate-install.ps1`: release validation for a clean Windows VM or
  Windows Sandbox. It runs a silent per-user install, then the self-test, then ensure mode
  without a stack. It then checks the task after a manual opt-in, a reinstall that keeps
  settings and the task, and an uninstall that removes program and task and keeps app data.
  Exit code 0 means every check passed.
- §5 "Updates" corrected: the app never builds or pulls images.

**Not run yet**: the validation script itself. This development PC has no Windows Sandbox
(enabling it is a system change), and running the installer here would change the owner's
profile. The script must pass on a clean VM before the installer is handed out.
