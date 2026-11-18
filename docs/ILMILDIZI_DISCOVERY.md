# IlmIldizi Integration — Discovery

Status: models read (read-only, source code only) on 2026-11-18; the resulting draft
contract is [ILMILDIZI_EDUEXPORT_CONTRACT.md](ILMILDIZI_EDUEXPORT_CONTRACT.md). The
IlmIldizi database has **not** been accessed and no IlmIldizi file has been changed.

## 1. Preconditions

| # | Precondition | Status |
|---|--------------|--------|
| 1 | Owner authorizes read-only audit of IlmIldizi source code (models only, no data) | Pending |
| 2 | Legal gate ([DATA_GOVERNANCE.md §7](DATA_GOVERNANCE.md#7-legal-gate)) | Pending |
| 3 | Agreement that the export adapter lives in the IlmIldizi repo and is reviewed there | Pending |
| 4 | Staging copy of IlmIldizi DB with synthetic or scrubbed data for integration tests | Pending |

No production database access is requested at any stage.

## 2. Target architecture

```text
IlmIldizi backend
  └─ export command / endpoint (in IlmIldizi repo, read-only queries)
       ├─ selects only contract fields
       ├─ drops direct identifiers
       ├─ learner_pseudonym = HMAC-SHA256(ILMILDIZI_EXPORT_SECRET, user_pk)
       ├─ generalizes quasi-identifiers (date only, age band, region)
       └─ writes JSONL + manifest, signs request
            │  HTTPS, HMAC-signed
            ▼
EduIntelligence ingestion API → contract validation → privacy checks
  → Bronze → Silver → Gold (ClickHouse)
```

Mode: scheduled daily batch first (ADR-0008); incremental by `updated_at` watermark once
a reliable change column is confirmed.

## 3. Audit procedure (once authorized)

1. List Django models relevant to: subjects, topics, tests/assessments, questions,
   attempts/results, per-question answers, timings.
2. For each model record: table, fields, types, nullability, FKs, indexes, row-count order
   of magnitude (from staging, not production).
3. Identify personal fields and free-text fields that may contain personal data.
4. Identify a stable natural key per entity and a change-tracking column.
5. Fill the mapping table below. Every row needs a decision before contract drafting.

## 4. Field mapping template

| Source model.field | Type | Business meaning | Class | Transfer? | Transformation | Destination |
|--------------------|------|------------------|-------|-----------|----------------|-------------|
| _to be filled after audit_ | | | P0–P4 | yes / no / aggregate-only | | dataset.field |

Rules for filling it:

- `P4` and direct identifiers: Transfer = **no**, always.
- Free-text answers: **no** by default.
- Question text / answer keys: **no** in the first contract (IP, class P2).
- Timestamps: date (or week) only.
- User PK: only as `learner_pseudonym` via source-side HMAC.

## 5. Candidate datasets (from brief, to be validated)

| Dataset | Destination | Expected granularity |
|---------|-------------|----------------------|
| Test results | `assessment_attempts` | per attempt |
| Subjects | `dim_subject` | reference |
| Topics | `dim_topic` | reference |
| Questions (metadata only) | `dim_question` | reference |
| Correct/incorrect answers | `question_responses` | per answered item |
| Test duration | `assessment_attempts.completion_duration_s` | per attempt |
| Progress over time | derived in Gold | monthly aggregate |

## 6. Open questions for IlmIldizi owner

1. Are users under 18 present? How is age known (if at all)?
2. Do current terms of service / privacy notice cover analytical processing by a separate
   product? If not, what notice or consent change is needed?
3. Is region/school captured, and at what granularity?
4. Are there mock exams or paid-class results with different consent terms?
5. Which content (questions) is licensed from third parties and may not be analyzed or
   redistributed?
6. Expected volumes: attempts/day, responses/day, total history.
7. How are account deletions handled today, and can IlmIldizi emit deletion events?

## 7. Deliverables of Phase 3 discovery

- Completed mapping table (§4).
- `data/contracts/ilmildizi/*/v1.0.yaml` drafts.
- Export adapter design PR in the IlmIldizi repo (separate approval).
- Privacy review sign-off.
