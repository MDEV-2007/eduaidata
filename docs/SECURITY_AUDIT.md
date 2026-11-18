# Security Audit — 2026-11-17 (Phase 8)

Scope: repository `edu-intelligence` at Phase 8, local stack. Method: automated scans,
the test suite's security tests, and a manual review against ai.md §15 and
docs/SECURITY.md. This is an internal review, not an external penetration test; an
independent test is required before real data (see PRODUCTION_READINESS.md).

## Automated scans

| Check | Tool | Result |
|-------|------|--------|
| Python dependencies (runtime lock) | pip-audit | no known vulnerabilities |
| Dashboard dependencies (production) | npm audit --omit=dev | 0 vulnerabilities |
| Secrets in git history (17 commits) | gitleaks 8.21 | no leaks |
| Secrets in working tree | gitleaks --no-git | 21 hits, **all in git-ignored files** (`.env`, `.local/`, `.next/` build cache); nothing tracked |
| Static analysis | ruff (bandit `S` rules), mypy --strict | clean; S608 suppressed only in modules where table names come from fixed allow-lists and values are bound |
| Module boundaries | import-linter | kept |

## Review against ai.md §15 (security tests)

| Threat | Control | Evidence |
|--------|---------|----------|
| SQL injection | SQLAlchemy binding; ClickHouse server-side parameters; identifiers only from fixed sets (`GOLD_TABLES`, `SILVER_TABLES`, `_GROUPABLE`, request-independent strings) | code review; tests pass hostile filter values only through typed parameters |
| Broken access control | permission checked in services, not routers; privileged grants withheld until MFA | `test_access_control.py`, `test_auth.py` |
| IDOR | out-of-scope IDs return 404 (organizations, sources, jobs, datasets, models, projects, exports, API keys) | `test_access_control.py`, `test_data_platform.py::test_ingestion_access_is_scoped`, `test_public_api.py`, `test_research.py` |
| SSRF | no endpoint fetches a user-supplied URL; object store endpoint is configuration only | code review |
| Rate limiting | nginx per-IP (login 10/min, API 20/s); account lockout; per-key EduAPI limits | `test_lockout_after_max_failed_attempts`, `test_rate_limit_and_key_management_scope` |
| File upload validation | size cap, NUL sniff, extension per contract, SHA-256 vs manifest, record count, unknown fields, PII detectors | `test_data_platform.py` |
| Secrets exposure | `.env` ignored; API keys stored as hash; TOTP secrets encrypted at rest; logs redact tokens/emails/phones; Sentry scrubs headers/bodies | `test_unit.py`, `test_auth.py::test_mfa_secret_is_encrypted_at_rest`, gitleaks |
| Session security | httpOnly + SameSite=Strict cookies, refresh rotation with reuse detection, TOTP single use | `test_auth.py` |
| Privacy leakage | k-suppression (10 internal, 20 EduAPI), rounding, no learner endpoints, exports approved by a second person | `test_analytics.py`, `test_public_api.py`, `test_research.py` |
| Clickjacking / XSS | `X-Frame-Options: DENY`, CSP (`frame-ancestors 'none'`, same-origin sources), React escaping, chart tooltips escape labels | next.config.ts, components/charts.tsx |

## Findings fixed in this phase

| ID | Severity | Finding | Fix |
|----|----------|---------|-----|
| A-1 | High | TOTP secrets stored in plaintext (P1-F1) | Fernet encryption at rest, key required in production, migration command |
| A-2 | Medium | TOTP codes replayable within their window (P1-F2) | last used step recorded; reuse rejected |
| A-3 | Medium | Parallel refresh from two tabs revoked the session (P1-F3) | 15 s grace for rotated-out tokens without revocation |
| A-4 | High (availability) | Connection-pool deadlock under ~20 concurrent EduAPI requests | usage buffered in memory; larger pool, shorter timeout |
| A-5 | Low | No Content-Security-Policy on the dashboard | CSP added |
| A-6 | Low | `/metrics` would be reachable if routed | nginx returns 404; scraped on the private network only |

## Accepted / open risks

| ID | Risk | Status |
|----|------|--------|
| R-1 | CSP allows `'unsafe-inline'` scripts (Next.js bootstrap) | accepted; revisit with nonce-based CSP |
| R-2 | Model artifacts are joblib (pickle) files | mitigated: written only by the worker, SHA-256 verified before load; consider skops/ONNX |
| R-3 | Statistical tests treat attempts as independent (research) | documented in docs/RESEARCH.md |
| R-4 | No TLS in the local stack | production compose/nginx template enforces TLS + HSTS (docs/DEPLOYMENT.md) |
| R-5 | No external penetration test | required before real data |
| R-6 | Single-host deployment; no HA | accepted for v1 (ADR-0004) |

---

# Addendum — 2026-11-18 (extratask.md Phase 10 re-review)

Scope: modules added after Phase 8 — backup v2, Telegram archival and bot, external disk,
storage dashboard, semantic layer, Analytics Assistant, pull sync engine, and the
IlmIldizi `eduexport` app (branch `feat/eduexport`). Method: code review plus tests;
no external scanner or penetration test.

## Checked and holding (each covered by a test)

| Area | Control | Test |
|------|---------|------|
| Backup archives | AES-256-GCM per segment, header as AAD, final flag; tamper/truncate/reorder detected | `test_backup.py::test_tampering_is_detected` |
| Keys | never in archives, never sent to Telegram; never overwritten | `test_backup.py`, `TELEGRAM_ARCHIVAL.md` |
| Telegram token | not in logs or errors (httpx logs silenced, errors without URLs); container logs scanned | `test_telegram.py::test_interrupted_upload…` |
| Telegram bot | private chat + admin ids only; restore = scratch drill after confirmation | `test_telegram.py::test_bot_commands…` |
| Last copy | local, external and Telegram retention never remove a backup that exists nowhere else | `test_external_retention_never_drops_the_only_copy` |
| Storage dashboard | platform admins only; API mounts only the status snapshot, read-only | `test_operations.py` |
| Assistant | no generated SQL; approved operations/metrics only; LLM text with unvalidated numbers rejected; question text not audited (hash only) | `test_assistant.py` |
| Sync | HTTPS required, HMAC-signed requests, same contract/PII validation as uploads, real sources refused without explicit approval, page size bounded | `test_sync.py` |
| Deletions | pseudonyms from the deletions feed erased from bronze and silver | `test_sync.py::test_deletions_feed_erases_learner_rows` |
| eduexport (IlmIldizi) | disabled unless configured; HMAC + 300 s window + optional IP allow-list; SELECT-only; no direct identifiers or free text; tampered cursors → 400 | `backend/tests/test_eduexport.py` (11 tests) |

## Fixed during this review

| ID | Severity | Finding | Fix |
|----|----------|---------|-----|
| B-1 | Medium | Tampered eduexport cursor (bad date / non-numeric id) caused HTTP 500 | treated as 400; tests added |
| B-2 | Low | Sync client trusted page size from the source | rejects pages above `limit` records or 64 MB (checked after download) |
| B-3 | High (availability) | `httpx` was a dev-only dependency; the CLI (incl. `migrate`) failed in images | moved to runtime dependencies (df6c431) |
| B-4 | Low | ML training could compete with a running backup | PostgreSQL advisory lock; training defers |

## Accepted / open

| ID | Risk | Status |
|----|------|--------|
| R-7 | Bot API cannot delete Telegram messages older than 48 h | retention is report-only; archives are encrypted |
| R-8 | eduexport requests can be replayed within 300 s | read-only GETs; accepted |
| R-9 | Assistant has no per-user rate limit | authenticated users only; add if exposed beyond staff |
| R-10 | Erased learners remain in older encrypted backups and in approved gold aggregates | backups age out by retention; gold holds k-suppressed aggregates only |
| R-11 | eduexport `question_responses` orders by a joined column; may be slow on a very large table | run against a replica; add an `(completed_at, id)` index on Attempt if needed |
| R-12 | No external penetration test of the new surfaces | still required before real data (R-5) |
