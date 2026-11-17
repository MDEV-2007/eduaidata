# Production Readiness Review — 2026-11-17

Verdict: **ready for a production deployment with synthetic data only. Not ready for real
learner data** — blocked by the legal and governance items in section 1, which engineering
cannot close.

Legend: ✅ done and verified · ⚠️ done with a caveat · ❌ open.

## 1. Blocking for real data (owner / legal decisions)

| Item | Status | Owner |
|------|--------|-------|
| Legal review of ZRU-547 (localization, minors, registration) — DATA_GOVERNANCE §7 | ❌ | owner + lawyer |
| Controller / processor roles and data processing agreement with IlmIldizi | ❌ | owner |
| Data Protection Officer appointed | ❌ | owner |
| Hosting location compliant with data localization | ❌ | owner |
| Parental consent model for learners under 18 | ❌ | owner + lawyer |
| IlmIldizi source audit authorized; export adapter built and reviewed (Phase 3) | ❌ | owner, then engineering |
| External penetration test | ❌ | owner (vendor) |

The software enforces these gates: real-data contracts cannot be activated with
`legal_basis: pending`, and need a second approver.

## 2. Engineering checklist

| Area | Status | Evidence |
|------|--------|----------|
| Automated tests (unit, integration, access control, privacy, pipeline, ML, research, API) | ✅ 66 passing | `apps/api/tests`, CI |
| Lint, strict typing, module boundaries | ✅ | ruff, mypy --strict, import-linter, tsc, eslint |
| Dependency vulnerabilities | ✅ none known | SECURITY_AUDIT.md |
| Secrets in repository | ✅ none | gitleaks |
| Authentication: Argon2id, MFA for privileged roles, encrypted TOTP secrets, single-use codes, lockout | ✅ | test_auth.py |
| Authorization and tenant isolation (IDOR → 404) | ✅ | test_access_control.py and module tests |
| Privacy: identifier detection, k-suppression (10 / 20), rounding, approval-gated gold, governed exports | ✅ | test_data_platform, test_analytics, test_public_api, test_research |
| Audit log append-only (DB trigger) | ✅ | test_audit_log_is_append_only |
| Backups encrypted; restore drill | ✅ passed 2026-11-17 | BACKUP_RESTORE.md |
| Monitoring, alerts, error reporting | ⚠️ configured, not exercised against a running Prometheus/Grafana (local disk limits) | OPERATIONS.md |
| Performance baseline | ✅ ~110 req/s per API process; 25.7k rows/s import | PERFORMANCE.md |
| TLS, HSTS, CSP, secure cookies in production | ⚠️ configured and syntax-checked; not run with a real certificate | DEPLOYMENT.md |
| Deployment: manual, approval-gated, backup first | ⚠️ workflow written, not executed (no production host yet) | deploy.yml |
| CI on GitHub | ⚠️ workflow written; repository not pushed, never ran on GitHub | ci.yml |
| Documentation | ✅ | docs/ |

## 3. Known limitations accepted for v1

Single host, no HA (ADR-0004) · monthly trend granularity · Rasch only (no 2PL/3PL) ·
research p-values assume independent attempts · CSV/Markdown exports only · CSP allows
inline scripts · usage counters may lose up to 10 s of data on a crash · Alertmanager
routing not bundled. Full list: BACKLOG.md "known issues" sections.

## 4. Before the first production deploy

1. Decide hosting (localization) and domain; create the server; DNS.
2. Push the repository to a private GitHub repo; confirm CI is green; protect `main`.
3. Create the `production` environment with required reviewers and the deploy secrets.
4. Fill the production `.env` (new random secrets; Fernet key; backup passphrase kept
   off-host).
5. Obtain certificates; first install per DEPLOYMENT.md; create the super admin; enroll MFA.
6. Start monitoring; route alerts; schedule backups and copy them off-host.
7. Run `scripts/restore.sh --scratch` on the server against its first backup.
8. Keep `EI_ENVIRONMENT=production` with synthetic sources only until section 1 is closed.
