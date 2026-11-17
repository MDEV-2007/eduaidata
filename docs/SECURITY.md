# Security

Status: Draft (Phase 0).

## 1. Principles

Secure by default, least privilege, deny by default, backend-enforced authorization
(hidden UI controls are not a control), every privileged action audited.

## 2. Threat model (top risks)

| Threat | Mitigation |
|--------|------------|
| Re-identification from aggregates | k-thresholds, complementary suppression, rounding ([DATA_GOVERNANCE.md §3](DATA_GOVERNANCE.md#3-anonymization-and-disclosure-control)) |
| PII leaking into warehouse | Contract field allow-list; unknown fields rejected; PII detectors (regex for phone/email/Telegram handle) on string columns fail the job |
| Broken access control / IDOR | Organization scope resolved server-side from the token; every repository query takes `allowed_org_ids`; authorization tests per endpoint |
| Cross-tenant leakage in ClickHouse | Service layer injects `organization_id IN (...)`; no raw SQL from clients; parametrized queries only |
| SQL injection | SQLAlchemy Core/ORM, ClickHouse parameter binding; no string-built SQL |
| Malicious upload | Size limit, MIME + magic-byte check, CSV/JSON/Parquet only, parsed in worker with resource limits, no formula evaluation, stored outside web root |
| SSRF via source URLs | Pull connectors only to allow-listed hosts; block private/link-local ranges |
| Credential stuffing | Argon2id, rate limits per IP and account, lockout with backoff, MFA for privileged roles |
| Secret exposure | `.env` not committed, secret scanning in CI (gitleaks), keys hashed at rest |
| Insider misuse | Audit log for every export, raw access, role change; dual approval for exports |
| Supply chain | Pinned dependencies, lockfiles, Dependabot, `pip-audit` / `npm audit` in CI |

## 3. Authentication

- Dashboard users: email + password (Argon2id). JWT access token 15 min, refresh token
  7 days, rotated on use, stored server-side (revocable), sent as `HttpOnly; Secure;
  SameSite=Strict` cookie.
- MFA (TOTP) required for Super Admin, Platform Admin, Data Engineer.
- EduAPI: API key `ei_live_<prefix>_<secret>`; only prefix + SHA-256 hash stored; shown
  once; rotation and revocation supported; per-key scopes and rate limits.
- Source systems (ingestion): per-source credential + HMAC request signing
  (timestamp + body hash, 5-min window) to prevent replay.

## 4. Authorization (RBAC)

Permissions are `resource:action`. Roles are sets of permissions; users hold roles per
organization (`organization_id` NULL = platform scope).

| Permission | Super Admin | Platform Admin | Data Eng | Analyst | ML Eng | Researcher | Org Admin | API Consumer |
|---|---|---|---|---|---|---|---|---|
| `system:manage` | ✓ | | | | | | | |
| `org:read` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | own org | own org |
| `org:manage` | ✓ | ✓ | | | | | own | |
| `user:manage` | ✓ | ✓ | | | | | own org | |
| `source:manage` | ✓ | ✓ | ✓ | | | | | |
| `contract:approve` | ✓ | ✓ | | | | | | |
| `ingestion:run` | ✓ | ✓ | ✓ | | | | | |
| `bronze:read` | | | ✓ | | | | | |
| `silver:read` | | | ✓ | | | | | |
| `silver:read:approved` | | | | | ✓ | | | |
| `gold:read` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | own org | scoped |
| `dataset:prepare` | | | ✓ | | | | | |
| `dataset:promote` | ✓ | ✓ | | | | | | |
| `dataset:export:request` | | | ✓ | ✓ | ✓ | ✓ | | |
| `dataset:export:approve` | ✓ | ✓ | | | | | | |
| `model:train` | | | | | ✓ | | | |
| `model:approve` | ✓ | ✓ | | | | | | |
| `privacy:configure` | ✓ | | | | | | | |
| `apikey:manage` | ✓ | ✓ | | | | | own org | |
| `audit:read` | ✓ | ✓ | | | | | own org | |

Cell values other than empty mean granted; `own`/`own org`/`scoped` means the grant is
held per organization. `tests/test_rbac_matrix.py` parses this table and fails if code
(`modules/identity/rbac.py`) diverges.

Rules: no one approves their own export request; Super Admin actions are audited like
everyone else's; Super Admin has no `bronze:read` by default (break-glass only, audited).

## 5. Audit log

Append-only PostgreSQL table (`INSERT` only for the app role; `UPDATE`/`DELETE` revoked).
Fields: `id, occurred_at, actor_type, actor_id, organization_id, action, resource_type,
resource_id, ip_hash, request_id, outcome, metadata (no PII)`.

## 6. Data protection

- TLS everywhere external; internal services on a private Docker network.
- PostgreSQL and ClickHouse with separate least-privilege users per service.
- Object storage buckets private; presigned URLs ≤ 5 minutes.
- Backups encrypted (age/GPG) before leaving the host.

## 7. Logging

Structured JSON. A redaction filter removes `password`, `token`, `authorization`,
`api_key`, `cookie`, emails and phone patterns. No request bodies are logged for
ingestion endpoints.

## 8. Mandatory security tests

SQL injection, broken access control, IDOR (every `/{id}` endpoint tested with another
org's ID), SSRF, rate limiting, file upload validation, secret scanning, PII leakage test
on Gold outputs.

## 9. Vulnerability reporting

Report privately to the maintainer. Do not open public issues for vulnerabilities.
