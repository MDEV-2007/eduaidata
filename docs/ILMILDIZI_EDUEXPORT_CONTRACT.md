# IlmIldizi `eduexport` — Data Contract (DRAFT v1.5.0)

Status: **draft v1.1.0** (1.1.0: `response_time_ms` may be null). Implemented in IlmIldizi on branch `feat/eduexport`** (authorized
by the owner on 2026-11-18; not merged, not deployed, disabled until configured).
Tested only with synthetic fixtures; an IlmIldizi-generated sample passes the draft
contracts in `data/contracts/ilmildizi/` (`tests/test_ilmildizi_contract.py`). No
IlmIldizi database was accessed and no real data was read. Connecting to production and
importing real learner data each still need explicit authorization and the legal gate
([DATA_GOVERNANCE.md §7](DATA_GOVERNANCE.md)).

Facts below are marked **verified** (seen in source code), **assumption** or **unknown**.

## 1. Principles

- Read-only: `eduexport` only runs SELECTs; it never writes to IlmIldizi tables.
- Pull: EduIntelligence calls IlmIldizi on its schedule; IlmIldizi never pushes.
- Minimum data: only the fields in §4; unknown fields are rejected by EduIntelligence.
- Pseudonymised at the source: `learner_pseudonym = HMAC-SHA256(EDUEXPORT_SECRET,
  "profile:" + Profile.pk)` (hex). The secret lives only in IlmIldizi; EduIntelligence
  can never reverse it.
- No direct identifiers, no free text, no question text, no answer keys.
- Does not duplicate IlmIldizi dashboards: only row-level records that EduIntelligence
  needs for psychometrics, longitudinal and topic analysis are exported.

## 2. Source facts (verified in code)

| Model | Relevant fields | Notes |
|-------|-----------------|-------|
| `tests_app.Attempt` | id, profile (FK), test (FK, nullable), started_at, completed_at, score (percent), correct_answers, wrong_answers, skipped_answers, is_completed, is_cheating_flagged, rasch_score | **no `updated_at`** |
| `tests_app.AttemptAnswer` | attempt, question, is_correct, answered_at (nullable), time_spent_sec (nullable), selected_choice, text_answer, open_answers, ai_score | free-text fields present |
| `tests_app.TestSet` | id, subject, title, category, is_random, is_live_mock, is_premium, created_at, updated_at | no versioning |
| `tests_app.Question` | id, subject, topic, difficulty, category, question_type, points | **no timestamps, no versioning** |
| `tests_app.Subject` | id, name, slug, exam_category | |
| `learning.Topic` | id, title, subject, category | |
| `accounts.Profile` | telegram_id, telegram_username, google_id, avatar_url, region (free text), school | direct identifiers: never exported |

Deletions: `Attempt.profile` and `AttemptAnswer.attempt` are `on_delete=CASCADE` — deleting
a profile removes its history in IlmIldizi without a trace (**verified**).

## 3. Transport

```
GET /api/eduexport/v1/<dataset>?cursor=<opaque>&limit=<1..5000>
Headers: X-EduExport-Key-Id, X-EduExport-Timestamp (unix s),
         X-EduExport-Signature = hex(HMAC-SHA256(key, "GET\n<path>\n<query>\n<timestamp>"))
```

- HTTPS only; timestamps older than 300 s rejected; key per environment; IP allow-list.
- Datasets: `assessment_attempts`, `question_responses`, `labels`, `deletions`.
- Response:

```json
{
  "contract": "assessment_attempts", "contract_version": "1.0.0",
  "generated_at": "2026-11-18T02:00:00Z", "is_synthetic": false,
  "records": [ ... ], "next_cursor": "opaque", "has_more": true
}
```

- Cursor = `(completed_at, id)` of the last record, base64; records ordered by it. Only
  completed attempts are exported, so a record's position never moves.
- Late changes (AI grading of open answers, manual corrections) happen after completion
  and there is no `updated_at` (**verified**). Mitigation: each run also re-reads the last
  30 days (`?since=` window); EduIntelligence de-duplicates on the natural key
  (ReplacingMergeTree). A real `updated_at` on Attempt would remove this cost (**proposal**).

## 4. Field mapping

### 4.1 `assessment_attempts` (one row per completed attempt)

| Export field | Source | Transform | Class |
|--------------|--------|-----------|-------|
| attempt_key | Attempt.id | `"att:" + id` (EduIntelligence → uuid5) | P1 |
| learner_pseudonym | Attempt.profile_id | HMAC-SHA256 at source | P3 |
| assessment_key | Attempt.test_id | `"test:" + id`; attempts without a test are skipped | P1 |
| subject_key | TestSet.subject_id | `"subj:" + id`; no subject → skipped | P0 |
| grade_level | — | `0` = unknown (IlmIldizi stores no grade, **verified**) | P0 |
| assessment_type | TestSet | `is_live_mock` or category in certificate/bba/cefr → `mock`; `is_random` → `practice`; category history → `practice` | P0 |
| assessment_date | Attempt.completed_at | date in Asia/Tashkent | P1 |
| question_count | correct + wrong + skipped | sum | P1 |
| correct_count / incorrect_count / unanswered_count | correct_answers / wrong_answers / skipped_answers | none | P1 |
| total_score | correct_answers | none | P1 |
| normalized_score | Attempt.score | clipped to 0–100 | P1 |
| completion_duration_s | completed_at − started_at | seconds, clipped to 0–21600 | P1 |
| age_band | — | not exported (no birth date, **verified**) | — |
| region_code | Profile.region | **not exported in v1** (free text, quasi-identifier); v2 may map to ISO 3166-2:UZ after owner approval | P3 |

Excluded rows: `is_completed = false`, `is_cheating_flagged = true`, attempts of staff /
teacher / test accounts (**unknown**: needs a reliable role flag from the owner).

### 4.2 `question_responses` (one row per answered item of an exported attempt)

| Export field | Source | Transform | Class |
|--------------|--------|-----------|-------|
| attempt_key | AttemptAnswer.attempt_id | `"att:" + id` | P1 |
| question_key | AttemptAnswer.question_id | `"q:" + id` | P1 |
| subject_key | Question.subject_id, else TestSet.subject_id | `"subj:" + id` | P0 |
| topic_key | Question.topic_id | `"topic:" + id`, nullable | P0 |
| learner_pseudonym | via attempt | HMAC at source | P3 |
| is_correct | AttemptAnswer.is_correct | `null` for AI-graded types (open_written, writing_task) | P1 |
| response_time_ms | time_spent_sec | × 1000; `null` when not measured (G1) | P1 |
| response_date | answered_at, else attempt completed_at | date | P1 |

Never exported: `text_answer`, `open_answers`, `matching_data`, `ai_grading_note`,
`open_grading`, `selected_choice` (v1; distractor analysis may justify it in v2).

### 4.3 `labels`

Subject.name, Topic.title, TestSet.title (`kind` subject / topic / assessment).
Questions get a neutral label `"<subject> Q<id>"`, never their text. EduIntelligence's
label API rejects anything resembling contact details.

### 4.4 `deletions`

Tombstones `{learner_pseudonym, deleted_at}` for deleted profiles, so EduIntelligence can
erase the learner's rows. Implemented: `ExportTombstone` rows are written by self-service account
deletion and by any `Profile` delete; deleted (inactive) accounts are no longer exported.

## 5. Gaps and decisions for the owner

| # | Gap | Proposal |
|---|-----|----------|
| G1 | `time_spent_sec` nullable; canonical `response_time_ms` was required | **done (v1.1.0)**: canonical field optional, ClickHouse column Nullable (migration 0005), IlmIldizi exports `null`; medians use measured times only |
| G2 | no `updated_at` on Attempt / AttemptAnswer | **done (v1.2.0)**: trigger-filled change log on IlmIldizi (`eduexport/0002`), change feed + invalidations; EduIntelligence orders rows by `source_revision` |
| G3 | no grade level | `0` = unknown; analytics treat grade 0 as "not recorded" |
| G4 | Question / TestSet not versioned | **done (v1.3.0)**: content versions in IlmIldizi (`tests_app/0041`), exported as `question_version` / `assessment_version`; EduIntelligence keeps one item per (question, version) |
| G5 | profile deletion leaves no trace | **done**: `ExportTombstone` + `deletions` feed (EduIntelligence does not consume it yet) |
| G6 | staff/test accounts mixed with learners | **done**: only `Profile.role = student`, active, non-staff accounts are exported |
| G7 | minors present? consent wording? | legal gate, before any real data |

## 6. Implementation steps (each needs approval)

1. Owner approves this contract (and the legal gate for real data).
2. Authorized PR in the IlmIldizi repo: `eduexport` app (read-only views, HMAC auth,
   pseudonymisation, tombstones) with tests on synthetic fixtures.
3. EduIntelligence pull sync engine (already built against a synthetic `eduexport`
   simulator, see docs/SYNC_ENGINE.md) pointed at IlmIldizi **staging**.
4. Separate authorization before production and before importing real learner data.

## 7. Schema change for v1.1.0 (ClickHouse migration 0005)

`ALTER TABLE ei_bronze|ei_silver.question_responses MODIFY COLUMN response_time_ms
Nullable(UInt32)` — reviewed 2026-11-18.

- **Upgrade:** existing values are kept; the mutation rewrites the column's parts (fast at
  the current size; on very large tables run it in a quiet window). Applied locally:
  both columns `Nullable(UInt32)`, no unfinished mutations.
- **Reads:** gold `quantileExact` and the analytics response-time mean
  (`RESPONSE_TIME_EXPR`) skip NULLs; a month with no measured time yields NULL, never 0
  (`tests/test_response_time.py`).
- **Old backups:** a backup taken before 0005 restores with the old column type and an
  `ei_meta.schema_migrations` without 0005; the next `migrate-clickhouse` re-applies it.
  Verified with a scratch restore of `20261117T135043Z-monthly` (passed).
- **Rollback:** there is no down migration. Rolling back the application is safe with the
  Nullable column (older code never writes NULL). Reverting the column to `UInt32` would
  fail while NULLs exist and is not needed.

## 8. Contract v1.2.0 (G2 change feed)

- New optional field `source_revision` (integer) on both record datasets.
- `change_head` → `[{source_revision: H}]`; `mode=changes` on `assessment_attempts` and
  `question_responses`; dataset `invalidations`
  (`attempt_key`, `question_key|null`, `reason`, `source_revision`).
- Backward compatible: v1.1.0 consumers keep the snapshot cursors; new fields are optional.
- IlmIldizi side: branch `feat/eduexport-change-tracking` (stacked on `feat/eduexport`);
  triggers tested on SQLite and PostgreSQL 16.

## 9. Contract v1.3.0 (G4 content versions)

- `question_responses.question_version` (optional): the question content version the answer
  was graded against; `assessment_attempts.assessment_version` (optional): the test content
  version at attempt start. NULL = answered before versioning existed.
- A version changes only when the content hash changes (body, type, options and their
  correctness, pairs, accepted answers, sub-questions, grouped key, reference answer).
- EduIntelligence: ClickHouse `0007` (ADD COLUMN + `ei_gold.question_cells_v2`), analytics
  and Rasch calibration per (question, version); `question_key` stays stable, so v1.2.0
  consumers are unaffected.
- IlmIldizi side: branch `feat/content-versioning` (stacked on #3, includes #2).
- Rule (ADR 0012, owner decision M5): a content or key change is a new item/version in
  EduIntelligence; versions, including 0 (before versioning) and 1, are stored separately
  and never merged automatically.

## 10. Contract v1.4.0 (change feed follows finished transactions, audit H1)

- Problem in v1.2.0/v1.3.0: the change `seq` is taken when the trigger runs, but the row is
  visible only after commit. A transaction holding seq 100 can commit after one holding
  101; a consumer that moved past 101 never sees 100 (reproduced on PostgreSQL 16).
- IlmIldizi stores the writing transaction id (`txid`, `pg_current_xact_id()`) on every
  change row and serves only rows with `txid < pg_snapshot_xmin(pg_current_snapshot())`,
  in `(txid, seq)` order. Every transaction below that horizon has finished, and later
  transactions always get larger ids, so the consumed set has no gaps. An open
  transaction holds later changes back; it never causes them to be skipped.
- `source_revision` = `txid` (grows in reading order); `change_head` = horizon − 1.
- Cursors stay opaque. v1.2.0 change cursors are rejected (400); EduIntelligence refuses
  a change feed older than 1.4.0 and change-feed state built from one.
- Record fields: as v1.2.0 (`data/contracts/ilmildizi/*.v1.4.0.yaml`).
- IlmIldizi side: branch `feat/eduexport-change-tracking` (PR #3).

## 11. Contract v1.5.0 (v1.4.0 + content versions)

- v1.4.0 feed semantics plus the v1.3.0 fields `question_version` / `assessment_version`
  (section 9). v1.3.0 YAMLs were replaced by `*.v1.5.0.yaml`; v1.3.0 was never used with
  real data.
- IlmIldizi side: branch `feat/content-versioning` (PR #4).
- PostgreSQL semantics (IlmIldizi `docs/eduexport.md`): a long *writing* transaction holds
  the feed back until it ends (nothing is lost); read-only transactions (pg_dump, reports)
  do not; xid8 is 64-bit (no wraparound); the feed is read from the primary. After a
  pg_dump/restore into a new cluster the transaction-id counter restarts: a stored cursor
  at or above the new horizon gets HTTP 409 `cursor_ahead`, and the consumer's sync state
  must be reset and the source re-snapshotted.
