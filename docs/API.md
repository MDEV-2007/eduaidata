# EduAPI v1

Interactive reference (always available, also in production): `GET /api/public/docs`
(OpenAPI JSON: `/api/public/openapi.json`). Code: `apps/api/src/eduintel/modules/api_keys/`.

## Purpose and limits

EduAPI gives external organizations **aggregated** statistics about their own
organization. It never serves individual learner data; there is no endpoint, parameter or
filter that identifies a learner.

| Control | Value |
|---------|-------|
| Data | the organization's published (approved) gold version only |
| Cell threshold | cells describing fewer than **20** learners are excluded (internal analytics: 10) |
| Rounding | every count (attempts, responses, assessments, distribution buckets, cells) rounded to the nearest 5 |
| Tenant | fixed by the key; no organization parameter exists |
| Data kind | fixed by the key: real (`ei_live_…`) or synthetic (`ei_syn_…`) |

Cells built before learner counts were recorded (ClickHouse migration 0004) have no
learner count and are excluded until the next import rebuilds gold.

## Keys

- Created by holders of `apikey:manage` in the organization (Organization Admin, Platform
  Admin, Super Admin) on the API page of the dashboard or `POST /api/v1/api-keys`.
- Format `ei_<live|syn>_<prefix>_<secret>`. Only the prefix and SHA-256 of the full key are
  stored; the key is shown once.
- Scopes: `analytics:read`, `datasets:read`, `models:predict`.
- Expiry: default 365 days (max 730).
- **Rotation** issues a new key with the same settings; the old key keeps working for 24
  hours so clients can switch. **Revocation** is immediate.
- Every creation, rotation and revocation is in the audit log.

## Requests

```http
GET /api/public/v1/overview?date_from=2026-01-01&subject_id=… HTTP/1.1
Authorization: Bearer ei_live_abcd2345ef_…
```

| Endpoint | Scope | Returns |
|----------|-------|---------|
| `GET /overview` | analytics:read | attempts, average / approx. median score, completion, coverage, quality, freshness |
| `GET /trends?granularity=month\|quarter\|year` | analytics:read | per-period averages (3+ periods required) |
| `GET /subjects` | analytics:read | per-subject averages, distribution, last change |
| `GET /topics` | analytics:read | correct / completion rates, strong / weak, common mistakes |
| `GET /questions?order=…&limit=…` | analytics:read | correct rates, discrimination, IRT difficulty |
| `GET /assessments` | analytics:read | per-assessment statistics |
| `GET /datasets` | datasets:read | published version metadata |
| `POST /models/performance/predict` | models:predict | prediction for a hypothetical profile from the deployed model |

Filters (analytics endpoints): `date_from`, `date_to`, `subject_id`, `grade`,
`assessment_type`, `topic_id`. Filters a view cannot apply are listed in
`ignored_filters`. Formulas: [ANALYTICS_METRICS.md](ANALYTICS_METRICS.md).

## Rate limits

Per key, per minute (default 60, configurable per key). Headers on every response:
`X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`. Over the limit:
`429 rate_limited` with `Retry-After`. nginx additionally limits per IP.

## Errors

```json
{"error": {"code": "insufficient_scope", "message": "API key lacks scope datasets:read", "request_id": "…"}}
```

| Status | Code |
|--------|------|
| 401 | `invalid_api_key` (missing, unknown, revoked, expired, wrong data kind) |
| 403 | `insufficient_scope` |
| 404 | `no_published_version` |
| 400 | `no_deployed_model` |
| 422 | `validation_error` |
| 429 | `rate_limited` |

## Usage analytics

Every authenticated request is counted per key, day, endpoint and status class with total
latency (`api_usage_daily`); `GET /api/v1/api-keys/{id}/usage` and the dashboard show it.

## Versioning

The version is in the path. Breaking changes ship as `/api/public/v2`; v1 remains for at
least 6 months after v2 is released. Additive fields may appear in v1 at any time.
