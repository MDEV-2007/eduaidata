# IlmIldizi → EduIntelligence data contract (v1.5.0)

Status: **technically implemented, legal_basis `pending`** (real data cannot activate).
History and field-level rationale: [../ILMILDIZI_EDUEXPORT_CONTRACT.md](../ILMILDIZI_EDUEXPORT_CONTRACT.md).
Inventory and privacy classes: [DATASET_INVENTORY.md](DATASET_INVENTORY.md).

## Machine-readable artefacts

| Artefact | Path |
|---|---|
| Record schemas (fields, types, required, privacy class, natural key, retention, quality rules) | `data/contracts/ilmildizi/<dataset>.v1.5.0.yaml` |
| Envelope + manifest schema (JSON Schema 2020-12) | `data/contracts/ilmildizi/eduexport.v1.5.0.envelope.schema.json` |
| Synthetic example payloads | `data/contracts/ilmildizi/examples/v1.5.0.synthetic.json` |
| Source field allowlist (enforced on every page) | IlmIldizi `backend/eduexport/export.py` `FIELDS` |

`apps/api/tests/test_contract_examples.py` keeps the examples, the YAML and the schema consistent.

## Transport

- `GET /api/eduexport/v1/manifest` — contract version, datasets, field allowlists, modes.
- `GET /api/eduexport/v1/<dataset>?limit=1..5000&cursor=<opaque>[&mode=changes]`. Any other
  parameter → `400 unknown_parameter`. Read-only: other methods → `405`.
- HTTPS only (client refuses `http://` except loopback tests). HMAC-SHA256 request signature
  over `GET\n<path>\n<sorted query>\n<unix ts>`, ±300 s, per-key secrets, optional IP allowlist.
- Envelope: `contract`, `contract_version`, `generated_at` (UTC, `YYYY-MM-DDTHH:MM:SSZ`),
  `is_synthetic`, `records`, `next_cursor`, `has_more`.
- Dates in records (`assessment_date`, `response_date`, `deleted_at`) are calendar dates in
  Asia/Tashkent (no time of day is exported).

## Datasets (v1.5.0)

| Dataset | Identity (natural key) | Modes | Cursor |
|---|---|---|---|
| `assessment_attempts` | `attempt_key` | snapshot, changes | snapshot `(completed_at, id)`; changes `(txid, seq)` |
| `question_responses` | `(attempt_key, question_key)` | snapshot, changes | snapshot `(completed_at, attempt_id, id)`; changes `(txid, seq)` |
| `labels` | `(kind, key)` | snapshot | `(kind, id)` |
| `deletions` | `learner_pseudonym` | snapshot | `id` |
| `invalidations` | `(attempt_key, question_key)` | snapshot | `(txid, seq)` |
| `change_head` | — | snapshot | position of the change feed |

## Cursor semantics

- Opaque, base64; ordering is deterministic; a page can be requested again with the same
  cursor and returns the same rows (idempotent while the data is unchanged).
- Snapshot cursors follow immutable completion order. The change feed follows **finished
  source transactions** (`txid`, v1.4.0), so a late-committing writer is never skipped;
  updates and deletions are delivered through the feed, not inferred from `updated_at`.
- `409 cursor_ahead`: the source database was restored. The run fails (`cursor_ahead`); after
  checking the source, an owner runs the audited `eduintel sync reset` and the next run
  re-snapshots without duplicates (natural-key dedup).
- The consumer advances its stored cursor only after the batch is imported (see
  [INTEGRATION_ARCHITECTURE.md](INTEGRATION_ARCHITECTURE.md#commit-protocol)).

## Deletion semantics

- `deletions`: account deleted at the source → every row of that pseudonym is erased in
  bronze/silver and gold is rebuilt (`warehouse/erasure.py`).
- `invalidations`: an attempt left the export (flagged, deactivated) or an answer was
  deleted → those rows are removed.

## Compatibility and evolution

- Major version must be **1**; the consumer refuses another major before reading data.
- Minor/patch versions are additive. A new record field requires a new contract version on
  both sides and an **approved active contract** in EduIntelligence before any page of that
  version is imported (unapproved version → run fails, nothing imported).
- Removing or retyping a field is a major change.
- The change feed requires ≥ 1.4.0.

## Ownership and retention

- IlmIldizi is the source of truth and owns the data; EduIntelligence holds a local copy.
- Silver retention `silver_24m` (per YAML); gold holds aggregates. Retention and deletion
  policy approval is an organizational requirement ([FINAL_ACTIVATION_CHECKLIST.md](FINAL_ACTIVATION_CHECKLIST.md)).
