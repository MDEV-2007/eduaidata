# EduIntelligence — final pitch-readiness audit

Date: 2026-11-21. Base: `main` at `e7d1684`; lifecycle fix merged as PR #12 (`9e0e14a`, CI 5/5
green) and deployed to the local stack; bounded first-import option on branch
`feat/bounded-sync-run` (see §5). Evidence below was collected on this date
unless marked "earlier" (2026-11-20, same session).

## Update 2026-11-21 (afternoon)

- PR #12 merged (`9e0e14a`), CI 5/5 green; local api and worker rebuilt from it (rollback tags
  `pre-9e0e14a`); `/ready` ok; worker restart shows a clean shutdown, no unclosed-client
  warnings.
- New gap found and fixed (branch `feat/bounded-sync-run`, not committed): `eduintel sync run`
  had no way to bound the first real import (it would pull the whole snapshot). Added
  `--max-batches N --batch-records M`; same gate, next run resumes from the cursor.
  Tests: `tests/test_sync_bounded_run.py` (bounded run then resume imports every record exactly
  once; invalid bounds rejected before any connection).
  Full suite with this change: 203 passed, 1 skipped, 0 failed; ruff, format and mypy clean.
- Source check (unauthenticated, 2026-11-21): `GET https://ilmildizi.uz/api/eduexport/v1/manifest`
  → `404 {"detail": "not found"}`, TLS verify 0: export installed but disabled (no keys).
- Local config presence: `EI_EDUEXPORT_URL/KEY_ID/SECRET` empty, `SOURCE_ID` set, approved
  `false`.
- Runbook with approvals, stages A–L and validation queries:
  `docs/REAL_DATA_INTEGRATION_RUNBOOK.md`.
- `ei_gold.student_performance` (per-learner table from migration 0002) is created but read by
  no code path; P3: drop or document before real data.

## 1. Executive verdict

**READY WITH CONDITIONS** for a Monday investor demo **on synthetic data**.
**NOT READY** for real IlmIldizi data: the legal and governance gate is open, there is a
single approver, and no production credential exists. This is by design, not a defect, and
must be presented as "integration built and tested; activation gated on governance".

Conditions for Monday: fix the PC clock (MFA fails otherwise), finish authenticator enrolment,
rebuild the worker and API with the lifecycle fix (or keep the running build, see §5), and
rehearse the demo in §10 once.

## 2. Verified completed functionality (evidence)

| Area | Status | Evidence |
|---|---|---|
| Local stack (api, worker, postgres, clickhouse, redis, seaweedfs, dashboard, nginx, backup) | Running, healthy | `docker compose ps`: all Up, healthchecks healthy; `/ready` → `{"postgres":true,"clickhouse":true}` |
| EduExport consumer: HMAC signing, TLS verification, manifest check, retry/backoff, gate before every request and commit, pending-cursor checkpoint, batch dedup | Implemented and tested | `modules/sync/client.py`, `engine.py`; `test_sync*.py` |
| Read-only probe (no persistence, PII/unknown-field/age_band/region_code checks) | Implemented and tested | `modules/sync/probe.py`; `test_sync_probe.py` |
| Real-data gate: `EI_EDUEXPORT_REAL_DATA_APPROVED`, active contracts, `legal_basis: pending` cannot activate | Enforced | flag `false` in running api; 4 contracts `legal_basis: pending` |
| Two-person rule for real contracts and real dataset versions | Enforced | `datasets/service.py` "Two-person rule"; `test_two_person_approval.py` |
| Bronze → Silver → Gold, k=10 small-cell suppression, dataset versioning and approval | Implemented and tested | `warehouse/gold.py`, `EI_GOLD_MIN_CELL_SIZE`; demo: 119 attempts in 14 suppressed cells |
| Synthetic/real isolation | Enforced in schema and queries | `is_synthetic` on sources, silver, gold; analytics filter `synthetic`; real source in its own org |
| Purge of one source (dry run + execute with verified backup) | Implemented and tested | `sync/purge.py`; `test_sync_purge.py` |
| Analytics API: overview, trends, subjects, topics, questions, assessments, activity, data-status | Implemented, values from ClickHouse gold | `analytics/service.py`; no hardcoded metrics found in dashboard (`grep` for random/mock/fake: none) |
| MFA for privileged roles (TOTP, secret encrypted at rest) | Enabled locally | `EI_REQUIRE_MFA_FOR_PRIVILEGED=true` in running api |
| Log redaction of bearer tokens, emails, secrets | Implemented | `core/logging.py` `redact_text` |
| Backup + restore drill (PostgreSQL + ClickHouse, chunked, sha256, Telegram off-site) | Passed | backup `20261120T151842Z-manual`: 5/5 chunks sha256 OK; scratch restore `passed`, live data fingerprint unchanged (earlier) |
| Real data imported | **None** | import jobs: real 0, synthetic 12 |
| Scheduler | Disabled | `scheduler_state eduexport_sync enabled=f interval=48` |

## 3. Findings

| Sev | Where | Problem | Impact | Fix | Effort | Verify |
|---|---|---|---|---|---|---|
| P1 (fixed locally) | `apps/api/src/eduintel/worker.py` `shutdown()` | Async ClickHouse client created in `startup()` was never closed; one failing close step skipped the rest; startup failure left Redis/DB/ClickHouse/heartbeat open (arq does not call `on_shutdown` then) | `Unclosed client session/connector` warnings, leaked sockets on every worker restart | `_close_resources()` closes heartbeat, ClickHouse, queue, DB independently; `startup()` cleans up on failure | done | `tests/test_worker_lifecycle.py` 5 tests: fail on old code (5 failed), pass on new |
| P2 (fixed locally) | `apps/api/src/eduintel/main.py` lifespan | Shutdown steps ran in sequence: one exception left ClickHouse and DB open; background tasks cancelled but not awaited | Leaks on API restart after a Redis error | `_shutdown()` helper, each step isolated and logged | done | full suite; ruff, mypy |
| P2 (fixed locally) | `modules/analytics/router.py` `get_clickhouse` | Concurrent first requests could each create a client; only the last was stored and closed | Leaked client per race | double-checked `asyncio.Lock` | done | full suite |
| P1 (founder) | Windows clock | PC clock 91 s behind real time (09:01:41 vs 09:03:12 UTC); containers follow it | Every TOTP code rejected; MFA enrolment impossible | Settings → Date & time → Sync now (or `w32tm /resync /force` as admin) | 2 min | compare `docker compose exec api date -u` with phone |
| P1 (founder) | identity | Super admin has not enrolled an authenticator (0/1); no `platform_admin` exists | Privileged pages hidden under MFA; two-person approvals impossible | Enrol after clock fix; create a second person's `platform_admin` account; that person enrols | 15 min + second person | role query in §4 |
| P2 | identity | No MFA recovery codes or reset command | Lost phone = privileged access lost until DB edit | Post-pitch: `eduintel reset-mfa <email>` CLI. Workaround below (§9) | 1 h | test |
| P2 | identity | Login has per-account lockout but no per-IP rate limit | Brute force spread over accounts | Acceptable while nginx binds 127.0.0.1 only; add IP limiter before any public deployment | 1 h | test |
| P2 | backup | No local backup since 2026-11-20 15:18 UTC observed at 10:12 UTC today | Larger data-loss window | Check backup scheduler log; run `eduintel backup run --kind manual` before the demo | 5 min | `eduintel backup list` |
| P3 | EduExport | Allowlist cannot use this PC: public IP changed between 2026-11-20 (`185.139.138.126`) and 2026-11-21 (`185.139.138.18`); no VPN adapter | Allowlist would break sync | Decide: static IP (ISP confirmation), VPN with fixed exit, or no allowlist with written risk acceptance | external | `api.ipify.org` |

No P0 found: no secret in Git or logs, no real data present, no path from synthetic to real
organizations, gate fails closed.

## 4. Tests and checks executed (2026-11-21)

| Check | Result |
|---|---|
| `tests/test_worker_lifecycle.py` on fixed code | 5 passed |
| Same tests on `HEAD` worker (regression proof) | 5 failed (as expected) |
| Full API suite (`scripts\dev.ps1 test`, `-W default`) | exit 0: 201 collected, 200 passed, 1 skipped; no `Unclosed client session/connector` warnings; 2 test-only warnings (httpx per-request cookies deprecation in `test_auth.py`, unclosed file in `test_ml.py:37`) |
| `ruff check .` / `ruff format --check .` | All checks passed / 164 files formatted |
| `mypy src` | Success: no issues in 120 source files |
| Local `/ready` | postgres true, clickhouse true |
| Role/MFA query | super_admin 1 (MFA 0), researcher 1 (0), ml_engineer 1 (0); no platform_admin |
| Clock comparison | Windows and api container 91 s behind internet time |
| IlmIldizi server (founder-run, 2026-11-21) | backup script hash = main `f1b89c8e…`; passphrase present 600 root; off-site rclone to B2 ok for 3 nights; 0 files due for retention; 61 GB free; admin MFA: 1 privileged, 1 confirmed |

CI was not re-run for the local changes (not pushed).

## 5. Local code changes (uncommitted, branch `fix/worker-clickhouse-lifecycle`)

- `apps/api/src/eduintel/worker.py`: `startup()` → `_open_resources()` with cleanup on
  failure; `shutdown()` bookkeeping only when started; `_close_resources()`.
- `apps/api/src/eduintel/main.py`: `_shutdown()` helper for the lifespan.
- `apps/api/src/eduintel/modules/analytics/router.py`: lock around shared client creation.
- `apps/api/tests/test_worker_lifecycle.py`: 5 regression tests.
- `docs/FINAL_PITCH_READINESS_AUDIT.md`: this file.

The running containers still use the build from `6d10919`/`e7d1684`; the leak only shows at
worker restart, so the demo is not affected if the fix is not deployed before Monday.

## 6. Production server status

EduIntelligence has **no production server**: it runs locally (Docker Desktop, nginx on
127.0.0.1:8080). The only server is IlmIldizi (`/opt/ilmildizi`, Contabo), which hosts the
EduExport producer. SSH from this PC needs a password (`Permission denied (publickey,password)`),
so the server evidence above was run and pasted by the founder.

Server facts: IlmIldizi runs the candidate image `ilmildizi-web:candidate-20261120` (earlier);
public manifest `GET /api/eduexport/v1/manifest` → `404 not found` (export disabled, earlier);
nightly encrypted backup + B2 off-site healthy.

Read-only server check still to run (founder):

```bash
cd /opt/ilmildizi
docker ps --format '{{.Names}} {{.Image}} {{.Status}}'
docker inspect ilmildizi-web-1 --format '{{.Config.Image}} {{index .Config.Labels "com.docker.compose.project.config_files"}}'
free -h; df -h /
curl -s -o /dev/null -w '%{http_code}\n' https://ilmildizi.uz/api/eduexport/v1/manifest   # 404 = export off
grep -oE '^EDUEXPORT_[A-Z_]+=' backend/.env | sort -u     # names only; expected: none yet
```

## 7. Real-data integration readiness

| # | Item | Status |
|---|---|---|
| 1 | API contract | Finalized in code: v1.5.0 envelope schema and examples; real contracts still drafts v1.1.0 with `legal_basis: pending` |
| 2 | Source id | Real source "IlmIldizi eduexport" in org `ilmildizi`, id set in `EI_EDUEXPORT_SOURCE_ID` |
| 3 | Credentials | **None created** (`EI_EDUEXPORT_SECRET` empty in running api; no `EDUEXPORT_KEYS` on server) |
| 4 | Network | HTTPS to `ilmildizi.uz` reachable; manifest 404 (export off) |
| 5 | IP allowlist | Not usable from this PC (dynamic IP); decision pending |
| 6 | Source authorization | Not given |
| 7 | Legal basis | Not documented (ZRU-547 review, consent model for minors, DPA, data owner, hosting/localization, state register, privacy notice: all unchecked in `docs/DATA_GOVERNANCE.md`) |
| 8 | Field mapping | Technically allowlisted (`export.py` `FIELDS`, consumer rejects unknown fields); not formally approved |
| 9 | Retention/deletion | `retention: silver_24m` in contracts; deletions/invalidations datasets implemented; not formally approved |
| 10 | Approval flag | `false` (correct) |
| 11 | Idempotency | Yes: natural-key ReplacingMergeTree, batch dedup, cursor after import; second run imports 0 (tests) |
| 12 | Dry run | Yes: `eduintel sync probe --limit 100` |
| 13 | Tiny controlled import | Yes after approval: manual sync is a tracked job, same gate |
| 14 | Post-import verification | Yes: Datasets → Details, `/analytics/data-status`, purge as rollback |

Ordered activation path (each step separately approved):
`docs/integration/PRODUCTION_CONFIGURATION.md` Stages 0–7.

## 8. Exact remaining server commands

1. Optional fresh no-prune backup and restore drill: commands prepared in this session
   (`/root/backup-noprune.sh`; never `restore.sh --media-file`, it writes into the live media
   volume).
2. Credentials (Stage 1): only after §7 items 5–9 are signed off. Runbook Stage 1 recreates
   `web` with `--no-build` and the same compose files; image must stay the same.

## 9. Deployment and rollback (local EduIntelligence)

Deploy the lifecycle fix (after review/commit approval):

```powershell
cd C:\Users\Murodulla\Desktop\edu-intelligence
docker tag eduintel-api:latest eduintel-api:pre-lifecycle; docker tag eduintel-worker:latest eduintel-worker:pre-lifecycle
docker compose -f docker-compose.yml -f docker-compose.dev.yml -f docker-compose.desktop.yml build api worker
docker compose -f docker-compose.yml -f docker-compose.dev.yml -f docker-compose.desktop.yml up -d --no-deps api worker
```

No migration is involved. Rollback: `docker tag eduintel-api:pre-lifecycle eduintel-api:latest`
(same for worker) and the same `up -d --no-deps api worker`.

MFA lost-phone workaround (local only, super admin's own account, then re-enrol):
`docker compose exec postgres psql -U <user> -d eduintel -c "UPDATE users SET mfa_secret=NULL, mfa_enabled_at=NULL, mfa_last_step=NULL WHERE email='<email>'"`.

## 10. Monday demo sequence (8 minutes, synthetic data only)

1. Problem (1 min): schools have assessment data but no safe, comparable analytics.
2. Architecture (1 min): `docs/integration/INTEGRATION_ARCHITECTURE.md` diagram; producer API
   on IlmIldizi, no database access, pseudonyms only.
3. Data in (1.5 min): Synchronization page on org "Synthetic Demo 2026-11-20"; show job
   history (received/imported/duplicates/rejected) and the gate reason for the real source
   (`real_data_not_approved`).
4. Privacy (1.5 min): Datasets → Details: contract, suppression counts; analytics page shows
   suppressed cells as blank, the Synthetic badge, two-person approval.
5. Analytics (2 min): overview, trends, subjects, topics, question difficulty. The Active
   learners tile shows "unavailable" for this org because its gold v2 predates
   `activity_cells`; say so ("unavailable is not zero"), do not run a new import just before
   the pitch.
6. Next step (1 min): the activation checklist in §7 — what is missing is governance, not code.

Do not show: the real-source organization as if it had data, ML results as validated
(models are trained on synthetic data only).

## 11. Honest limitations and risks

- No real data has ever flowed end to end; every number in the demo is synthetic.
- Single-machine deployment; scaling story is architectural (ClickHouse, workers), not measured.
- One approver today; the two-person rule cannot be demonstrated with real roles until a second
  person enrols.
- ML: 2 model versions exist locally, trained on synthetic data only; no claim of predictive
  accuracy is supported.
- Legal gate open; IlmIldizi users have not been informed (no privacy notice update).

## 12. Founder checklist

- [ ] Sync the Windows clock; confirm container time matches the phone.
- [ ] Enrol the authenticator for `admin@eduintel.localhost`; store the password and MFA in a
      password manager (the scratchpad copy is temporary).
- [ ] Approve commit/deploy of the lifecycle fix, or keep the current build for Monday.
- [ ] Run one local backup before the demo; confirm it appears in `backup list`.
- [ ] Rehearse §10 once on the running stack.
- [ ] After the pitch: second approver, legal items in §7, IP decision, then Stage 1.
