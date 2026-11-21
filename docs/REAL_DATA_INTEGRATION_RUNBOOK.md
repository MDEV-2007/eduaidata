# Real-data integration runbook — IlmIldizi → EduIntelligence

Status on 2026-11-21: technically ready for a bounded pilot; **not authorized**. No credential
exists, the export is disabled on the server (`GET /api/eduexport/v1/manifest` → `404`), the
real-data gate is `false`, and no real record has been imported. Commands for the server side
are in `docs/integration/PRODUCTION_CONFIGURATION.md` (Stages 0–7); this runbook adds the
approvals, validation queries and the bounded first import.

## 1. Architecture

IlmIldizi Django (`backend/eduexport`, read-only views over its own DB) → HTTPS
`/api/eduexport/v1/{manifest,labels,assessment_attempts,question_responses,deletions,invalidations}`
(HMAC-SHA256 over method, path, sorted query, timestamp; ±300 s; per-minute rate limit;
optional IP allowlist; pseudonym = HMAC of the profile id with a server-only secret) →
EduIntelligence `sync` (gate checked before every request and every commit) → import job →
`ei_bronze` (raw, 30 days) → `ei_silver` (validated, ReplacingMergeTree on natural keys) →
`ei_gold` (aggregates, k = `EI_GOLD_MIN_CELL_SIZE` = 10 suppression, versioned, two-person
approval for real data) → `/api/v1/analytics/*` → dashboard. No database link between the
systems.

## 2. Approvals required (none exists today)

| # | Approval | Who provides it | Evidence to keep |
|---|---|---|---|
| 1 | Data owner authorizes sharing IlmIldizi assessment data with EduIntelligence | IlmIldizi data owner (founder/legal entity director) | Signed decision |
| 2 | Legal basis per data category; ZRU-547 review incl. localization | Lawyer | Written opinion; exact wording goes into the contracts' `legal_basis` |
| 3 | Consent model for learners under 18 (or another lawful basis) | Lawyer + data owner | Consent text / basis memo |
| 4 | DPA IlmIldizi ↔ EduIntelligence; privacy notice shown to IlmIldizi users | Data owner + lawyer | Signed DPA; published notice |
| 5 | Field allowlist (`backend/eduexport/export.py` `FIELDS`) | Data owner + DPO/privacy lead | Approved list matching the manifest |
| 6 | Retention (`silver_24m` in contracts) and deletion handling | Data owner | Policy text |
| 7 | Second approver: a `platform_admin` who is not the importer, MFA enrolled | Founder appoints; the person enrols themselves | Account exists, MFA enabled |
| 8 | Network policy: allowlist IP (static/VPN) or written acceptance of no allowlist | Founder | ISP/VPN confirmation or signed risk acceptance |
| 9 | Go-ahead for each stage below (credentials, gate, probe, import, scheduler) | Founder, in writing | Message/ticket per stage |

## 3. Environment variable names (values never printed)

IlmIldizi `backend/.env`: `EDUEXPORT_KEYS`, `EDUEXPORT_PSEUDONYM_SECRET` (create once, never
rotate), `EDUEXPORT_ALLOWED_IPS`, `EDUEXPORT_IS_SYNTHETIC=False`, `EDUEXPORT_RATE_LIMIT_PER_MINUTE`.
EduIntelligence `.env`: `EI_EDUEXPORT_URL`, `EI_EDUEXPORT_KEY_ID`, `EI_EDUEXPORT_SECRET`,
`EI_EDUEXPORT_SOURCE_ID`, `EI_EDUEXPORT_REAL_DATA_APPROVED`. Presence check without values:

```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml -f docker-compose.desktop.yml exec -T api sh -c 'for v in EI_EDUEXPORT_URL EI_EDUEXPORT_KEY_ID EI_EDUEXPORT_SECRET EI_EDUEXPORT_SOURCE_ID; do eval "x=\${$v-}"; [ -n "$x" ] && echo "$v set" || echo "$v EMPTY"; done; echo "approved=$EI_EDUEXPORT_REAL_DATA_APPROVED"'
```

Today: URL, KEY_ID, SECRET empty; SOURCE_ID set; approved=false.

`$C` below = `docker compose -f docker-compose.yml -f docker-compose.dev.yml -f docker-compose.desktop.yml`.

## 4. Stages

| Stage | Action | Expected | Stop if | Rollback |
|---|---|---|---|---|
| A Synthetic contract test | `scripts\dev.ps1 test -Pytest "tests/test_sync.py tests/test_sync_probe.py tests/test_sync_bounded_run.py tests/test_contract_examples.py"` | all pass | any failure | — |
| B Connectivity | `curl -s -o NUL -w "%{http_code} %{ssl_verify_result}" https://ilmildizi.uz/api/eduexport/v1/manifest` | before Stage 1: `404 0`; after: `401 0` | TLS ≠ 0, timeout | — |
| C Credentials (server Stage 1 + local Stage 2) | `eduexport-server-setup.sh`, then `set-eduexport-credentials.ps1 -PairFile … -Apply` | key id printed, secret never; gate reason `real_data_not_approved` | image changed, pending migrations, 404 after recreate | restore `.bak-eduexport-*` on server, recreate web; local `.env` backup |
| D Probe (read-only) | after approvals 1–8 and contracts: set `EI_EDUEXPORT_REAL_DATA_APPROVED=true`, recreate api+worker (`--no-build`), `$C exec -T api eduintel sync probe --limit 100` | exit 0, `"problems": []`, manifest 1.5.x, no unknown fields, no PII hits, `age_band`/`region_code` empty | exit ≠ 0 or any problem | set flag `false`, recreate api+worker |
| E Contracts | Sources → IlmIldizi eduexport → Contracts: author submits v1.5.0 with the recorded legal basis; second approver approves; old v1.1.0 drafts rejected | 2 active real contracts | author = approver (refused by design) | reject contracts |
| F Dry run | Stage D is the dry run: validates in memory, writes only an audit entry | as D | as D | — |
| G Two-person | Second approver logged in with MFA | approvals recorded with two user ids | — | — |
| H Bounded import | take a backup first: `$C exec backup eduintel backup run --kind manual`; then `$C exec -T worker eduintel sync run --max-batches 1 --batch-records 500` | each dataset `error: null`; at most 500 attempts and 500 responses imported; cursor saved | any `error`, rejected > 0 without explanation | `eduintel sync purge --source <id>` (dry run, then `--execute --confirm-source <id> --backup-id <verified id> --reason …`) |
| I Verify records | queries in §5 | counts match job, 0 duplicates, real flag, one org | any mismatch | purge |
| J Layers/suppression | §5 gold queries; Datasets → Details | suppressed cells have null values; gold version pending approval | numbers in suppressed cells | purge |
| K Dashboard | org IlmIldizi, Data = Real; second approver approves gold; check Active learners, overview, trends, subjects, topics, questions | values from approved version; suppressed shown blank | values on unapproved data | reject version |
| L Scheduler | after two clean manual runs (second run imports 0 new for unchanged data) and written approval: Synchronization → 48 h → Enable | first scheduled run succeeds; Overview freshness updates | failures, rate-limit log lines on IlmIldizi | Disable scheduler |

A full (unbounded) run: `$C exec -T worker eduintel sync run` — continues from the saved
cursor; repeat until every dataset reports 0 new records.

## 5. Validation queries (ClickHouse; counts only, no learner rows)

Run with `$C exec -T clickhouse clickhouse-client -q "<query>"`; `<org>` = IlmIldizi org id,
`<src>` = `EI_EDUEXPORT_SOURCE_ID`.

```sql
-- I: counts and duplicates per layer (silver is deduplicated by FINAL)
SELECT 'bronze', count() FROM ei_bronze.assessment_attempts WHERE source_id = '<src>'
UNION ALL SELECT 'silver', count() FROM ei_silver.assessment_attempts FINAL WHERE source_id = '<src>'
UNION ALL SELECT 'silver distinct', uniqExact(attempt_id) FROM ei_silver.assessment_attempts FINAL WHERE source_id = '<src>';
-- isolation: real source only in its org, never synthetic
SELECT organization_id, is_synthetic, count() FROM ei_silver.assessment_attempts FINAL
WHERE source_id = '<src>' GROUP BY 1, 2;            -- exactly one row: <org>, false
-- pseudonyms only (no emails/phones/names)
SELECT countIf(match(learner_pseudonym, '@|\\+?\\d{9,}')) FROM ei_silver.assessment_attempts FINAL WHERE source_id = '<src>';  -- 0
-- J: suppression holds
SELECT countIf(suppressed AND learners IS NOT NULL) FROM ei_gold.activity_cells WHERE organization_id = '<org>';  -- 0
```

PostgreSQL: import jobs for the source (`accepted_rows`, `rejected_rows`, `status`) via
`/api/v1/analytics/data-status?organization_id=<org>&synthetic=false` or Datasets → Details;
audit entries `sync.probe`, `sync.batch`, `sync.completed`/`sync.failed`, `sync.purge` and approvals in the Audit log.

## 6. Rollback

- Stop pulling: set `EI_EDUEXPORT_REAL_DATA_APPROVED=false`, recreate api+worker; disable the
  scheduler. Every request and commit re-checks the gate.
- Remove imported real data: `eduintel sync purge` (dry run → execute with a verified,
  restore-tested backup id). Deletes bronze/silver rows of that org+source, raw files, sync
  states; marks gold versions stale and rebuilds.
- Revoke access at the source: `eduexport-server-setup.sh --rotate` then `--remove-key <old>`,
  or clear `EDUEXPORT_KEYS` and recreate web (export returns 404).

## 7. Troubleshooting

| Symptom | Cause | Action |
|---|---|---|
| `404` on manifest after Stage 1 | env file not read (wrong path) or image lacks PR #6 | check `backend/.env` under the compose project dir; image commit |
| `401` with credentials | clock skew > 300 s, wrong key id/secret | sync Windows time; re-run credential script |
| `403` | IP not allowlisted | update `EDUEXPORT_ALLOWED_IPS` or remove allowlist (approved) |
| `429` / `rate_limited` | over `EDUEXPORT_RATE_LIMIT_PER_MINUTE` | client retries with `Retry-After`; lower frequency |
| gate reason `no_active_contract:*` | contracts not approved | Stage E |
| gate reason `real_data_not_approved` | flag false | intended until Stage D |
| dashboard "—"/unavailable | no approved gold version / older build | approve version (second person) |
| MFA codes rejected | PC clock drift | Settings → Date & time → Sync now |
