# Data Contracts

Status: Draft (Phase 0).

A data contract is the only way data enters EduIntelligence. It is a versioned,
machine-readable agreement between a source and EduIntelligence describing exactly which
fields are sent, their types, classification, legal basis and transformation.

## 1. Lifecycle

`draft → in_review → approved → active → deprecated → retired`

- Approval requires Platform Admin + DPO ([DATA_GOVERNANCE.md §9](DATA_GOVERNANCE.md#9-roles-in-governance)).
- Only `active` contracts accept data. A payload declares its contract version; mismatch
  rejects the whole job.
- Versioning is semver. **Minor**: add optional field. **Major**: remove/rename field,
  change type or class. A major version runs in parallel with the old one until
  migration ends.

## 2. Format

Contracts are YAML files in `data/contracts/<source>/<dataset>/v<major>.<minor>.yaml`,
loaded into PostgreSQL on approval. JSON Schema for payload validation is generated from
the contract.

```yaml
contract: assessment_attempts
version: 1.0.0
source: example-source            # registry slug
owner: data-team@example.org      # role mailbox, not a person
legal_basis: pending               # pending | consent | contract | public_task
delivery:
  mode: batch_file                 # batch_file | api_push | api_pull
  format: jsonl                    # csv | jsonl | parquet
  schedule: "0 2 * * *"            # source-side, UTC
  max_file_mb: 200
natural_key: [source_attempt_key]
fields:
  - name: source_attempt_key
    type: string
    required: true
    class: P1
    destination: attempt_id
    transform: uuid5(source_id, value)
  - name: learner_pseudonym
    type: string
    pattern: "^[a-f0-9]{64}$"
    required: false
    class: P3
    destination: learner_pseudonym
    transform: none                 # already HMAC'd by source
  - name: correct_count
    type: integer
    min: 0
    required: true
    class: P1
    destination: correct_count
quality_rules:                    # typed rules on destination columns; no free-form expressions
  - {type: between, field: completion_duration_s, min: 1, max: 21600}
  - {type: sum_equals, fields: [correct_count, incorrect_count, unanswered_count], equals: question_count}
retention: silver_24m
```

Unknown fields in a payload fail validation (no silent drop), so a source cannot
accidentally start sending new personal data.

Registration-time checks (`modules/data_sources/contract_spec.py`): every required
canonical column is mapped; source types fit the destination; `natural_key` maps exactly
to the dataset's natural key; no field is class `P4`; no field name looks like a direct
identifier (name, phone, email, telegram, username, password, address, passport, PINFL,
birth date, IP, device ID, photo …). Canonical constraints (ranges, enums, the attempt
sum rule) always apply in addition to the contract's own.

Activation: a contract for a real (non-synthetic) source must be approved by someone other
than its author and must not have `legal_basis: pending`.

## 3. Payload envelope

```json
{
  "contract": "assessment_attempts",
  "contract_version": "1.0.0",
  "source_id": "…",
  "batch_id": "…",
  "generated_at": "2026-11-17T02:00:00Z",
  "record_count": 12345,
  "sha256": "…",
  "is_synthetic": false
}
```

The envelope is sent as a manifest alongside the file (batch) or as the request body
wrapper (API). `record_count` and `sha256` are verified before processing.

## 4. Validation outcomes

| Outcome | Job status |
|---------|-----------|
| Envelope invalid, checksum mismatch, unknown contract | `failed` (nothing loaded) |
| Unknown field present, PII detector hit | `failed` (nothing loaded, security alert) |
| Some rows fail type/quality rules | `partially_completed` if rejected ≤ threshold (default 2 %), else `failed` |
| All rows pass | `completed` |

Rejected rows are summarized in the import report (row number + rule), never echoed with
their values.

## 5. Registered contracts

| Source | Contract | Version | Status |
|--------|----------|---------|--------|
| synthetic | assessment_attempts | 1.0.0 | `data/contracts/synthetic/` |
| synthetic | question_responses | 1.0.0 | `data/contracts/synthetic/` |
| IlmIldizi | assessment_attempts, question_responses, labels, deletions, invalidations | 1.2.0 | **draft**, [ILMILDIZI_EDUEXPORT_CONTRACT.md](ILMILDIZI_EDUEXPORT_CONTRACT.md) |
