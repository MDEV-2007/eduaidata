# Real-data activation readiness — IlmIldizi → EduIntelligence (2026-11-20)

**Decision: NO-GO** for real data today. Technical preparation is complete and tested on
synthetic data; production state is only owner-reported, MFA is off locally, and the
organizational approvals do not exist. Nothing here activates anything.

Evidence key: **V** verified in code/tests on this PC · **O** reported by the owner, not
verified by Claude · **—** not done.

## 1. Architecture and data flow

IlmIldizi production (`https://ilmildizi.uz`, read-only `eduexport` app) → HTTPS, HMAC-signed
GET → EduIntelligence on the owner's Windows 11 PC: sync client (retry, error codes, gate guard)
→ manifest check → engine (cursor after commit) → ingestion (contract + PII validation) →
bronze/silver (ClickHouse) → gold (k-suppressed) → dashboards. No database connection between
the systems. Details: [integration/INTEGRATION_ARCHITECTURE.md](integration/INTEGRATION_ARCHITECTURE.md).

## 2. Production API compatibility

| Item | Status |
|---|---|
| Source code (`django-test-bot` main `0653503`): manifest, 6 datasets, `FIELDS` allowlist, rate limit, strict parameters | V (PR #6 merged; 25 export tests, 948 backend tests) |
| Consumer ↔ source end to end (real HTTP, local IlmIldizi of the same code, synthetic) | V (`test_e2e_ilmildizi` passed 2026-11-20) |
| Contract 1.5.0, change feed ≥ 1.4.0 (txid order), deletions, invalidations, HMAC-of-profile pseudonyms | V (code + tests) |
| Production image `ilmildizi-web:candidate-20261120`, eduexport migrations 0001–0003 applied, export 404, keys unset, `EDUEXPORT_IS_SYNTHETIC=False`, TLS valid | **O** — not verified (no SSH; from this PC the old host name resolved to a private address) |
| Production image contains the manifest endpoint (PR #6 of django-test-bot) | **—** unknown. If not, EduIntelligence refuses before any data request (manifest is required) |

## 3. Security assessment

| Control | Status |
|---|---|
| TLS certificate verification on (httpx default; no `verify=False` anywhere in `apps/api/src`) | V |
| HMAC-SHA256 over method/path/sorted query/timestamp, ±300 s, key ids → rotation | V |
| IP allowlist uses nginx `X-Real-IP` (not spoofable) | V (code); production value **O**: unset |
| Real-data gate: scheduling, run start, **every request** (client guard), **every commit** | V (`test_guard_runs_before_every_request`, engine `_assert_allowed`) |
| Probe refuses a real source before any HTTP request while approval is false | V (`test_probe_refuses_a_real_source_before_any_request`, live CLI run exit 3) |
| Logs/errors contain no record values (rejections keep row numbers; probe reports counts and contract field names) | V |

## 4. Data minimization and privacy

Exported: attempt/response facts, dates, scores, durations, keys, a pseudonym (P3, still
personal data). Never exported: names, usernames, Telegram, phone, e-mail, region, school,
birth date, credentials, messages, answer/question text, payments
([integration/DATASET_INVENTORY.md](integration/DATASET_INVENTORY.md)). Enforced at the source
(`FIELDS`), at the consumer (contract allowlist, unknown fields fail the file, PII detectors) and
by the probe, which also checks `age_band`/`region_code` stay empty for a real source (V).
Gold suppresses cells under k=10 learners (V: 762 + 119 suppressed = 881 in the demo).

## 5. Authentication and authorization

| Item | Status |
|---|---|
| Real-source contracts: author cannot approve; legal basis `pending` blocks activation | V |
| Real dataset versions (gold publication, silver training): importer, sync requester or schedule editor cannot approve/reject (403 "Two-person rule"); audit records `imported_by`, reviewer, `reviewed_at` | V (PR #8 merged; 4 tests) |
| Reviewer sees source, organization, datasets, accepted/rejected counts, suppressed cells, quality, contract version, timestamps, status and whether they may review | V API `GET /datasets/versions/{id}/review` + Datasets "Details" panel (this branch; 2 tests; UI type-checked and built, not browser-checked) |
| MFA | **Off locally** (owner decision). Compensating control until then: two-person rule + audit + loopback-only API. **Not sufficient for real data: MFA must be on before activation.** |

## 6. Import and idempotency

Cursor moves only after the import job completes (pending-cursor protocol); silver is a
ReplacingMergeTree on the natural key, so replays never duplicate; batch duplicates are counted;
retries 2-4-8 s with `Retry-After`; failures back off 30 min → 2 h → 6 h; one catch-up run after
downtime (V: `test_sync`, `test_sync_hardening`, `test_scheduler`).

## 7. Rollback procedure

1. Before any real import: `eduintel backup run --kind manual`, then
   `eduintel backup restore <id> --mode scratch` must say `passed`.
2. Source rollback (backup container):
   `eduintel sync purge --source <id>` (dry run) → review counts →
   `eduintel sync purge --source <id> --execute --confirm-source <id> --backup-id <id> --reason "<why>"`.
   Deletes only that source's bronze/silver rows and raw files, keeps import jobs as audit,
   forgets cursors, marks gold stale and rebuilds it for review; refuses if research pins gold
   (V: PR #7 merged; test proves the other source of the same organization is untouched).
3. Full fallback: `backup restore <id> --mode replace` (owner approval).

## 8. Monitoring and incident response

Desktop Synchronization page (mode, gate reasons, received/imported/duplicates/rejected,
checkpoints, job history), `job_events`, audit (`sync.probe`, `sync.completed/failed`,
`sync.purge`, `dataset.version_approved`), IlmIldizi `eduexport:` log lines. Incident: stop the
worker, set approval false, purge the source (§7), rotate the key
([integration/INTEGRATION_OPERATIONS.md](integration/INTEGRATION_OPERATIONS.md)).

## 9. Test results (2026-11-20, synthetic only)

| Suite | Result |
|---|---|
| EduIntelligence API (this branch, isolated `eduintel_pytest` + ClickHouse :8125) | **193 passed, 1 skipped** (skip = opt-in e2e) |
| ruff, format, mypy (120 files), lint-imports | clean |
| Dashboard tsc, lint, web build, desktop export | clean |
| E2E IlmIldizi ↔ EduIntelligence over HTTP | passed earlier today |
| Main CI `ffc9b0c` after PRs #7/#8 | **—** not seen (no browser/gh); #6/#7/#8 PR CI 5/5 green per owner screenshots |
| IlmIldizi backend | 948 passed (feature branch, SQLite) |

## 10. Remaining blockers

1. Production facts unverified by Claude (image contents, manifest endpoint, migrations).
2. Local MFA off.
3. Legal basis, guardian consent, DPA, named data owner, approved field list and retention,
   written activation authorization.
4. Network oddity on this PC: the former API host name resolved to 10.93.190.240; GitHub was
   intermittently unreachable.
5. Real contracts still `legal_basis: pending` (by design until item 3).
6. Local `api` image predates the probe/purge/review code: rebuild `api`/`worker` locally.

## 11. Activation steps (only after every blocker is closed, each needs authorization)

1. Rebuild local `api`/`worker` from main; `scripts\dev.ps1 status`.
2. Re-enable MFA (`EI_REQUIRE_MFA_FOR_PRIVILEGED=true`), enroll both reviewers.
3. Backup + scratch restore `passed`.
4. IlmIldizi: confirm the production image serves `GET /api/eduexport/v1/manifest` (unsigned → 404
   while keys are unset); issue one key; set `EDUEXPORT_KEYS`, `EDUEXPORT_PSEUDONYM_SECRET`,
   `EDUEXPORT_ALLOWED_IPS`; deploy by the normal process.
5. EduIntelligence: set `EI_EDUEXPORT_URL/KEY_ID/SECRET/SOURCE_ID` in `.env`.
6. Second person approves the real contracts with the recorded legal basis.
7. `EI_EDUEXPORT_REAL_DATA_APPROVED=true`; recreate api + worker.
8. `eduintel sync probe --limit 100`; continue only with zero problems.
9. One manual run; review counts in the Datasets "Details" panel; a second person approves gold.
10. Only then enable the scheduler.

## 12. Decision

**NO-GO** until blockers 1–3 are closed with evidence. Technical controls: ready.
