# Final activation checklist (real IlmIldizi data)

Activation is a separate, explicitly authorized step. Nothing in this document enables it.
Evidence for technical items: [INTEGRATION_TEST_REPORT.md](INTEGRATION_TEST_REPORT.md).

## Technical requirements

| # | Requirement | Status | Evidence |
|---|---|---|---|
| T1 | Export API implemented (pages, change feed, deletions, invalidations, manifest) | done, **not deployed** | IlmIldizi `feat/eduexport-manifest-ratelimit` (local commit) |
| T2 | Consumer implemented (client, engine, commit protocol, gate per request/commit) | done | eduaidata `feat/eduexport-consumer-hardening` |
| T3 | Authentication tested (signature, skew, wrong key, sessions refused, rotation via multiple keys) | done | IlmIldizi `test_eduexport`, consumer `test_sync*` |
| T4 | Contract compatibility tested (manifest, major version, approved contract per version) | done | `test_sync_hardening`, `test_sync` |
| T5 | Incremental sync tested (snapshot → change feed, late commits, corrections) | done | `test_sync`, e2e |
| T6 | Recovery tested (outage, cursor kept, resume, source restore reset) | done | `test_sync`, `test_scheduler` |
| T7 | Deletion handling tested | done | `test_sync::test_deletions_feed_erases_learner_rows` |
| T8 | Data integrity verified end to end (counts, no duplicates on re-sync, no PII, allowlist) | done (synthetic) | `test_e2e_ilmildizi` against local IlmIldizi |
| T9 | Backup and restore verified | done 2026-11-20 | backup `20261120T041419Z-manual`, scratch restore passed (twice) |
| T10 | Desktop UI verified (source state, quality counts, gate) | built and type-checked; **not browser-verified with a real source** | dashboard lint/tsc/builds |
| T11 | Security tests passed | done | allowlist, rate limit, read-only, test-host guards |
| T12 | IlmIldizi change deployed to production | **open** (needs approval) | — |
| T13 | Production export key issued and stored only in both `.env` files | **open** | — |
| T14 | `validate-install.ps1` on a clean Windows VM | **open** | DESKTOP_OPERATIONS §5 |
| T15 | MFA re-enabled on the local stack (`EI_REQUIRE_MFA_FOR_PRIVILEGED=true`) | **open** (disabled by owner) | — |
| T16 | Real contracts approved in EduIntelligence (`legal_basis` set) | **open** (blocked by O1–O7) | — |

## Organizational requirements (evidence required; none present)

| # | Requirement | Status |
|---|---|---|
| O1 | Legal basis for processing verified | not verified |
| O2 | Required consent (incl. guardians of minors) verified | not verified |
| O3 | Data-processing agreement signed | not signed |
| O4 | Data owner and roles identified in writing | not documented |
| O5 | Dataset/field allowlist approved ([DATASET_INVENTORY.md](DATASET_INVENTORY.md)) | not approved |
| O6 | Retention and deletion policy approved | not approved |
| O7 | Written activation authorization received | not received |

## Activation steps (only after every row above is done)

1. Fresh backup + scratch restore `passed`.
2. Deploy the IlmIldizi export change (normal deployment process, owner approval).
3. Issue a key; set `EDUEXPORT_KEYS` (IlmIldizi) and `EI_EDUEXPORT_*` (EduIntelligence).
4. Approve the real contracts with the recorded legal basis.
5. Set `EI_EDUEXPORT_REAL_DATA_APPROVED=true`; recreate api + worker.
6. **Probe first** (nothing is imported): `docker compose exec api eduintel sync probe --limit 100`
   (or `scripts\dev.ps1 probe`). It reads the manifest and one page per dataset, validates them
   in memory and prints counts only; the run is audited (`sync.probe`). Continue only if it
   reports no problems: no unknown fields, no PII hits, no rule rejections, `age_band` and
   `region_code` empty.
7. One **manual** run; verify counts, rejects, duplicates, no PII; only then enable the scheduler.
