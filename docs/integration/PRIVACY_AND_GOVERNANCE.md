# Privacy and governance

Technical controls exist; **they do not establish legal compliance**. The organizational
items in §2 must be verified with evidence before activation.

## 1. Technical controls (implemented)

| Control | Where |
|---|---|
| Data minimization: 6 datasets, explicit field lists; candidates A/B/D/E not exported | [DATASET_INVENTORY.md](DATASET_INVENTORY.md) |
| Field allowlist enforced at the source on every page (`500 field_allowlist`) | IlmIldizi `eduexport/export.py` `FIELDS`, `views.py` |
| Dataset allowlist, strict query parameters, read-only methods | IlmIldizi `views.py` |
| Contract allowlist at the consumer: unknown fields fail the whole file; active contract required per version | `ingestion/validation.py`, `data_sources` |
| PII detectors on string columns (phone, e-mail, handles) fail the import | `core/pii.py`, ingestion |
| Pseudonymous learner key: HMAC of the profile id with a source-only secret | IlmIldizi `export.pseudonym` |
| Encryption in transit: HTTPS only; request signing; ±300 s replay window; optional IP allowlist | both clients |
| Secret storage: `.env` on each side, never in UI, logs, IPC or git; values never displayed | stack `.env`, `EDUEXPORT_KEYS` |
| Credential rotation: several key ids accepted at once | `EDUEXPORT_KEYS="id1:s1,id2:s2"` |
| Rate limiting per key (default 300/min) | IlmIldizi `EDUEXPORT_RATE_LIMIT_PER_MINUTE` |
| Real-data gate (fail closed), checked before scheduling, before starting, before every request, before every commit | scheduler gate, engine `_assert_allowed`, client guard |
| Audit: every page served (key id, IP, dataset, count — no content); every sync completion/failure; scheduler changes | IlmIldizi log; EduIntelligence audit log + `job_events` |
| Deletion propagation: deletions/invalidations feeds erase bronze/silver rows and rebuild gold | `warehouse/erasure.py` |
| Retention: silver 24 months (contract `retention`), job events 30 days, backups per policy | contracts, `jobs/service.py`, BACKUP_STRATEGY |
| Access separation: export endpoints only accept service signatures (user sessions, even superuser, get 401); desktop reads need platform admin, changes need super admin | IlmIldizi tests; `desktop/router.py` |
| Four-eyes on real data: real-source contracts and real dataset versions (gold publication, silver training approval) cannot be reviewed by whoever authored, imported, requested the sync or changed the schedule; audit records `imported_by` and the reviewer | `data_sources/service.py`, `datasets/service.py` |
| Disclosure control on gold (k-thresholds) | [../DATA_GOVERNANCE.md](../DATA_GOVERNANCE.md) |

## 2. Organizational requirements (to be verified separately)

| Requirement | Status |
|---|---|
| Legal basis for processing learners' data (incl. minors) | **not verified** |
| User / guardian consent where the legal basis requires it | **not verified** |
| Data-processing agreement between data owner and operator of EduIntelligence | **not signed** |
| Named data owner and roles (controller, processor, responsible person) | **not documented** |
| Approved dataset/field allowlist ([DATASET_INVENTORY.md](DATASET_INVENTORY.md)) | **pending approval** |
| Approved retention and deletion policy | **pending approval** |
| Cross-border transfer review (data stays on one PC in the same country; backups go to Telegram — review required) | **not reviewed** |
| Written activation authorization | **not received** |

The contracts keep `legal_basis: pending`; a real source cannot activate them, and
`EI_EDUEXPORT_REAL_DATA_APPROVED=false`. Both must change only after every row above has
evidence.

## 3. Residual risks

- Pseudonyms are linkable within EduIntelligence and re-identifiable with the source secret.
- Small groups in exports/dashboards: rely on gold disclosure control; row-level silver stays
  restricted.
- Encrypted backups are archived to Telegram: confirm this is covered by the agreements.
- Local MFA is currently disabled on the desktop stack at the owner's request; it must be
  re-enabled before real data.
