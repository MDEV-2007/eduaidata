# EduIntelligence Desktop — release readiness (2026-11-20)

Evidence-based status of branch `feat/desktop-worker-foundation` (head `e4e5e7e`).
Verdict: **NO-GO** for real data; **conditional GO** for continued synthetic use on this PC.

## 1. Verified state

| Item | State | Evidence |
|---|---|---|
| eduaidata #1, #2 | merged | `origin/main`: `591a3ee`, `e0b4554` "Merge pull request #1/#2" |
| django-test-bot #5 | merged | `origin/main`: `baab995`; `e3784db` is an ancestor of `origin/main` |
| Desktop branch | pushed, based on latest `origin/main` | `rev-list --left-right --count origin/main...branch` = `0 8` (before the two fixes below) |
| Desktop PR | **unknown** | `gh` not signed in; repos are private (`api.github.com` 404 unauthenticated) |
| CI on GitHub | **unknown** | same; every CI job was reproduced locally (§6) |
| Local stack | running old images, DB at revision `0008` | `alembic_version` = `0008`; `/api/v1/desktop/status` on :8080 returns 404 |
| Local nginx | **published on `0.0.0.0:8080`** | `docker ps`; stack was started without `docker-compose.desktop.yml` |
| Real-data gate | closed | `EI_EDUEXPORT_REAL_DATA_APPROVED=false`; scheduler `enabled=false`, gate `source_not_configured` on the test API |
| `.env` export settings | `EI_EDUEXPORT_URL/KEY_ID/SECRET/SOURCE_ID` set | names only checked, values not read |

## 2. Fixed in this pass

- `apps/dashboard/src/components/desktop/shell.tsx`: privileged users without MFA now see an
  enrollment notice with a link to the console (desktop sign-in lands on `/desktop/`, which never
  showed the prompt; `EI_REQUIRE_MFA_FOR_PRIVILEGED=true` locally). Not exercised in a browser:
  the test API runs with MFA off.
- `apps/desktop/src/main.ts`: `--self-test` exited 0 without testing when another instance held
  the single-instance lock (false PASS). Now `SELF-TEST FAIL …`, exit 1. Verified both ways on the
  packaged build. `validate-install.ps1` stops running instances first.

## 3. Migration 0009 and backup

- 0009 only **adds** `job_runs`, `job_events`, `scheduler_state`, `worker_heartbeats` (+ indexes);
  foreign keys to `users` use `ON DELETE SET NULL`. No change to existing tables; no data rewrite.
  Downgrade drops only the four new tables (job history is lost, nothing else). ClickHouse: no
  change on this branch.
- Rehearsal on a scratch copy of the live local DB (`pg_dump` → `mig_check_0009`):
  `0008 → 0009 → 0008 → 0009` all succeeded, exact row counts of all 20 existing tables unchanged,
  scratch DB dropped, live DB still `0008`.
- Backup `20261120T041419Z-manual` (77.6 MB, 4 chunks) taken; scratch restore **passed**
  (11 PostgreSQL tables, 8 ClickHouse tables, 9,564,261 ClickHouse rows, 2 artifacts).
  Retention removed the local copy of `20261118T051912Z-manual` (still archived remotely).

Safe upgrade of the main local stack (needs owner approval):

```powershell
cd C:\Users\Murodulla\Desktop\edu-intelligence
function dc { docker compose -f docker-compose.yml -f docker-compose.desktop.yml @args }
dc exec backup eduintel backup run --kind manual          # fresh backup
dc exec backup eduintel backup restore <id> --mode scratch # must say "passed"
git checkout feat/desktop-worker-foundation                # or main after merge
dc up -d --build                                           # migrate runs 0009; nginx moves to 127.0.0.1
```

Rollback: stop `api` and `worker`, run `alembic downgrade 0008` with the new image
(`dc run --rm migrate alembic downgrade 0008`), then check out the previous commit and
`dc up -d --build`. Full fallback: `backup restore <id> --mode replace
--i-understand-this-overwrites-live-data` with the pre-upgrade backup.

## 4. Data pipeline (synthetic only)

Covered by passing tests (`tests/test_sync.py`, `test_ilmildizi_contract.py`,
`test_content_versions.py`, `test_data_platform.py`, `test_e2e_ilmildizi.py`):
HTTPS required and HMAC signatures; real-data guard and pending legal basis; full then incremental
sync; failure keeps the cursor and resumes; oversized pages rejected; change feed (late commits,
corrections, invalidations); deletions feed erases learner rows; source reset re-snapshots without
duplicates; question versions are separate items; synced pages go through the same contract and
PII validation as uploads (`sync/engine.py` → `ingestion.pipeline.process_import`).

Not verified: behaviour against the real IlmIldizi export (blocked by design), ClickHouse at
production volume beyond the 9.6 M local rows.

## 5. ML (synthetic, this PC)

| Workload | Time | Peak memory |
|---|---|---|
| Rasch 20k persons × 40 items | 0.26 s | 63 MiB |
| Rasch 100k × 60 | 1.44 s | 422 MiB |
| Score model, 8,000 learners (96k attempts) | 3.45 s | 58 MiB |

Rasch memory grows linearly (~4.2 KiB per person at 60 items): about 4 GiB at 1 M persons per
fit. Tests cover determinism, missing answers, extreme items, reproducible training, too-little
data refusal and the model lifecycle.

## 6. Tests run (2026-11-20, local equivalents of every CI job)

| Job | Result |
|---|---|
| API pytest | 166 passed, 1 skipped |
| ruff check / format, mypy, lint-imports | clean; 118 files typed; 1 contract kept |
| pip-audit (locked runtime deps) | no known vulnerabilities |
| Dashboard lint, tsc, web build, desktop export, `npm audit --omit=dev --audit-level=high` | clean / 0 vulnerabilities |
| Desktop `npm test`, `npm audit --audit-level=high` | 32/32; exit 0 (moderate build-time advisories only) |
| Packaged self-test | PASS alone; FAIL (exit 1) with the app open, as intended |
| Docker image builds, gitleaks | **not run** locally |

## 7. Blockers

Critical:
1. Real data: legal basis, data agreements, active (non-draft) contracts and explicit written
   approval are missing. Gate stays closed.
2. Main local stack exposes the API on all interfaces (`0.0.0.0:8080`). Fixed by starting it with
   `docker-compose.desktop.yml` (part of the upgrade in §3).

High:
3. GitHub PR and CI state unverified (`gh auth login` needed).
4. Main local stack lacks migration 0009 and the desktop endpoints; the app shows errors
   against it until the approved upgrade.
5. `validate-install.ps1` not yet run on a clean Windows VM.
6. Production export credentials sit in the local `.env` (unused while the gate is closed);
   clear them until authorized.

Medium:
7. Installer unsigned; default Electron icon.
8. Rasch memory at ~1 M persons per fit (§5).
9. Docker builds and gitleaks only in GitHub CI.

## 8. Release checklist

| # | Area | Status |
|---|---|---|
| 1 | Repository and PR status | Partial: PRs #1/#2/#5 merged; desktop PR state unknown |
| 2 | CI and automated tests | Local equivalents green; GitHub CI unverified |
| 3 | Database migrations | 0009 additive, rehearsed on a scratch copy; not applied to live |
| 4 | Backup and restore | Fresh backup + scratch restore passed |
| 5 | Security audit | Desktop controls verified (self-test); open: nginx `0.0.0.0`, unsigned installer, `.env` creds |
| 6 | Real-data authorization | **Missing** |
| 7 | Data pipeline validation | Synthetic: passed; real: blocked |
| 8 | ML validation | Synthetic: passed with scale measurements |
| 9 | Desktop UI/UX QA | Pages verified on the test API; MFA notice not browser-tested |
| 10 | Windows installer | Builds; clean-VM validation pending |
| 11 | Startup and background worker | Code + tests done; not on the main stack yet |
| 12 | Scheduler reliability | Tests pass (catch-up, backoff, lock, stale recovery) |
| 13 | Monitoring and logging | job_events, Logs page, ensure-stack log; Prometheus profile optional |
| 14 | Recovery and rollback | Documented (§3); downgrade rehearsed |

## 9. Main local stack upgrade (2026-11-20, owner-approved, local only)

- Pre-checks: backup `20261120T041419Z-manual` listed (`local=1`, archived) and scratch restore
  re-run: passed (11 PG tables, 8 CH tables, 9,564,261 rows); no `restore_check` /
  `restore_ei_*` left behind. No scheduled backup due before 2026-11-21 04:14Z, so local
  retention could not remove a copy during the upgrade.
- 0009 unchanged since `92e5387`: 4 `create_table`, 5 `create_index`, nothing else. ClickHouse:
  7/7 migrations applied, stored checksums match the files (no-op).
- `.env`: `EI_EDUEXPORT_URL`, `_KEY_ID`, `_SECRET` cleared (values not displayed);
  `EI_EDUEXPORT_REAL_DATA_APPROVED=false` kept. Rollback images tagged `eduintel-*:pre-0009`.
- Command: `docker compose -f docker-compose.yml -f docker-compose.dev.yml -f docker-compose.desktop.yml build`
  then `up -d` (this PC also uses the dev override for the loopback DB ports 5442/8124).
  Recreated: migrate, api, worker, backup, dashboard, nginx. Untouched: postgres, clickhouse,
  redis, objectstore and their volumes.
- Results: Alembic `0009`; migrate log "ClickHouse migrations applied: none"; exact row counts of
  all 20 PostgreSQL and 10 ClickHouse tables identical before/after (19,558,492 CH rows); volumes
  identical; all containers up, restart count 0; nginx `127.0.0.1:8080` only (netstat), the LAN
  address refuses; desktop endpoints answer 401 unauthenticated (route present, was 404);
  in-container service check: PostgreSQL, ClickHouse, Redis healthy, worker running, scheduler
  `eduexport_sync` disabled, gate `source_not_configured`, export URL/secret empty in api and
  worker; worker/api/backup logs: no outbound export requests, no errors.
- Desktop app now uses `127.0.0.1:8080` (stack folder = repository); its start-up requests reach
  nginx. Sign-in with a real account (password + MFA) is left to the owner.
