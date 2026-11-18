# G2 / G4 — Integration Risk Review and Implementation Plan (for approval)

Date: 2026-11-18. Status: **approved 2026-11-18.** Done: step 1 (IlmIldizi PR #2), step 2 (PR #3), step 3 (EduIntelligence change-feed consumer), step 4 (IlmIldizi content versions, `feat/content-versioning`), step 5 (EduIntelligence per-version items), step 6 (response-time histogram metric). Step 7: erasure batching done; eduexport snapshot paging (R7) and incremental gold (R9) deferred — measured cost is low and the snapshot runs once per source when the change feed is used. PR #1 stays
unmerged; no production access; real-data transfer stays off; legal gate not assumed.

Evidence levels: **verified** = read in source code at IlmIldizi `feat/eduexport` (06c16b7)
/ EduIntelligence `main` (da6d5a8), or measured locally on synthetic data; **unknown** =
needs production data or the owner. No source field is assumed to exist unless listed as
verified.

---

## 1. Verified facts

### 1.1 Change tracking in IlmIldizi (G2)

| Model | Timestamps / versions | Verified |
|-------|----------------------|----------|
| `tests_app.Attempt` | `started_at` (auto_now_add), `completed_at`; **no `updated_at`, no revision** | models.py |
| `tests_app.AttemptAnswer` | `answered_at`; **no `updated_at`, no revision** | models.py |
| `tests_app.Question` | **no timestamps, no version** | models.py |
| `tests_app.AnswerOption` | none | models.py |
| `tests_app.TestSet` | `created_at`, `updated_at` (auto_now), `is_archived` | models.py |
| History libraries | none (no simple_history / reversion / auditlog); `panel.AuditLog` records admin actions only | grep |

### 1.2 Places that change an attempt or its answers **after completion** (none touch a timestamp)

| # | Path | What changes | Verified |
|---|------|--------------|----------|
| M1 | `classroom/grading.py` (AI grades arrive for a mock) | `Attempt.score`, `correct/wrong/skipped_answers`; answers' `is_correct` | lines ~225–250, ~198 |
| (M2) | `tests_app/api.py` ~1074–1081 (open-answer AI grading) | `is_correct`, `open_grading` — **inside `finish_api`, before completion is saved: no G2 impact** | |
| (M3) | `tests_app/api.py` ~1195 (answers < 3 s marked "tavakkal") | `is_correct=False`, counters recomputed — **inside `finish_api`: no G2 impact** | |
| M4 | `teacher/api.py` ~697 + `_recompute_attempt` | teacher overrides `is_correct`; counters and score recomputed | |
| (M5) | `tests_app/cefr_api.py` `writing_review_api` ~282 | `ai_score`, `open_grading` — fields **not exported**; no impact unless a future contract adds them | |
| M6 | `tests_app/api.py:1754`, `panel/api.py:2447` | `is_cheating_flagged=True` via `QuerySet.update()` (bypasses `save()`/signals) | |
| M7 | `classroom/grading.py` `close_expired_attempts` → `finalize(moment=mock_attempt.deadline)` | `completed_at` is set to the **deadline, i.e. in the past** | |

Consequences for the v1.1.0 cursor `(completed_at, id)`:
- M1, M4: the corrected values are **never re-exported** (stale scores in EduIntelligence).
- M6: an attempt flagged after export **stays** in EduIntelligence.
- M7: an attempt completed by the sweep gets a `completed_at` **earlier than the cursor
  may already be** → it can be **skipped forever**. This is a correctness bug in the
  current eduexport design, not only a staleness issue.

### 1.3 Versioning and data loss in IlmIldizi (G4) — **verified by a throwaway synthetic test**

- Editing a question in the teacher UI (`teacher/api.py` `question_detail_api` →
  `_apply_type_data_json`) runs `question.choices.all().delete()` and re-creates options.
- `AttemptAnswer.selected_choice` is `on_delete=CASCADE` → **every historical answer that
  selected one of those options is deleted**. Probe: 2 answers before an edit, 1 after
  (the skipped answer survived). The attempt's `correct/wrong/skipped` counters are not
  recomputed, so attempt totals and answer rows disagree afterwards.
- `teacher/api.py` `question_delete_api` deletes the question when it belongs to no other
  test, even with answers; `AttemptAnswer.question` is `CASCADE` → probe: all answers gone.
- Question body/options are edited **in place** (same id, no version): responses given
  before and after an edit are indistinguishable.
- `panel/api.py` `_review_save_choice` changes the answer key (`AnswerOption.is_correct`)
  without re-grading stored answers (historical `is_correct` keeps the old key).
- `TestSet.has_attempts` documents that tests with attempts must be archived, not
  deleted; `Attempt.test` is `CASCADE`. Whether **every** delete path (incl. Django admin)
  honours it: **unknown**.
- Import commands delete "orphan" questions (`import_dtm_pdf`, `import_mcq_test`,
  `import_qa_test`); only `import_cefr_json` restricts to `attemptanswer__isnull=True`.

These are IlmIldizi data-integrity bugs that exist **independently of EduIntelligence**.

### 1.4 Response time (G1 follow-up)

- `tests_app/services/answering.py`: `time_spent_sec` = client-sent seconds, integer,
  clamped to 0–3600, and `0` is stored as `NULL` (`... or None`); overwritten on every
  re-answer (last visit, not cumulative).
- The web test page (`frontend/src/app/tests/[attemptId]/page.tsx`) **does not send
  `time_spent_sec`** (no occurrence in `frontend/src`). For web-UI answers the field is
  therefore expected to be NULL. Share of non-NULL values in production: **unknown**.
- EduIntelligence: gold `quantileExact(0.5)` skips NULLs; the question view mean of monthly
  medians now excludes NULL months (fixed in da6d5a8) but is still weighted by **all**
  responses of a month, not by timed responses.

### 1.5 ClickHouse, measured (local, synthetic, 2026-11-18)

| Item | Value |
|------|-------|
| silver `question_responses` | 5,471,217 rows, 23 active parts |
| silver `assessment_attempts` | 279,267 rows, 18 parts |
| gold question build pattern for the largest org (731,900 responses), `FINAL` + join | 0.082 s (0.020 s without FINAL) |
| primary-key pruning for one org | 12 of 23 parts (ORDER BY starts with `organization_id`; partitions are by month, not org) |
| analytics over `ei_gold.question_cells` | 0.009 s |
| mutations so far on silver/bronze response/attempt tables | 213 (retry clean-ups + erasures; each `ALTER … DELETE` rewrites parts) |

Production volumes: **unknown** (no production access).

---

## 2. Risks (ranked)

| ID | Risk | Severity | Evidence |
|----|------|----------|----------|
| R1 | Teacher question edit / delete silently deletes students' historical answers in IlmIldizi | **Critical** (IlmIldizi itself) | probe test |
| R2 | Sweep-finalised mock attempts back-dated → skipped by the eduexport cursor | High | M7 |
| R3 | Post-completion regrades and cheating flags never reach EduIntelligence | High | M1, M4, M6 |
| R4 | Responses before/after a question edit are merged in item statistics, Rasch calibration and discrimination | High | §1.3 |
| R5 | Answer-key changes do not re-grade history; IlmIldizi and EduIntelligence diverge from current key | Medium | `_review_save_choice` |
| R6 | Response-time metrics almost certainly empty for web-UI data; if present, client-reported, last-visit, second-resolution, 1 h cap | Medium (validity) | §1.4 |
| R7 | eduexport `question_responses` pages sort a join over all remaining answers each page → near-quadratic initial sync on Postgres | Medium (perf) | query shape |
| R8 | Erasure issues 4 `ALTER DELETE` mutations per deletions page; mutations accumulate | Medium (perf) | 213 mutations |
| R9 | Gold rebuild reads the whole organisation with `FINAL` on every import (linear growth) | Low now (0.08 s), grows with history | measured |
| R10 | Rotating `EDUEXPORT_PSEUDONYM_SECRET` splits every learner's history | Medium | design |
| R11 | Duplicates: silver de-duplicates by natural key via ReplacingMergeTree `FINAL`; any future query without `FINAL` double-counts | Low (all current gold/analytics paths use FINAL or gold) | code |

---

## 3. G2 design — synchronization correctness

### 3.1 Options considered

| Option | Catches `.update()` (M6) | Catches `save(update_fields=…)` | Back-dated M7 | Deletes | Effort |
|--------|:-:|:-:|:-:|:-:|---|
| A. `updated_at = auto_now` on Attempt/AttemptAnswer | **no** | only if every call site adds the field | yes | no | low, fragile (every `update_fields` / `.update()` call site) |
| B. Django signals → outbox table | **no** (`.update()` skips signals) | yes | yes | yes (post_delete) | medium |
| **C. PostgreSQL triggers + sequence (recommended)** | yes | yes | yes | yes | medium |
| D. Reconciliation only (re-read window + key digests) | partly | partly | partly | yes (by diff) | medium, eventually consistent |

**Recommendation: C, plus D as a weekly safety net.**

### 3.2 Source side (IlmIldizi, new fields — none exist today)

- New sequence `eduexport_change_seq`; new nullable column `export_seq BIGINT` on
  `tests_app_attempt` and `tests_app_attemptanswer` (indexed).
- `BEFORE INSERT OR UPDATE` trigger sets `export_seq = nextval(...)` on both tables, so
  every change — including `QuerySet.update()` — gets a new, strictly increasing number.
- `AFTER DELETE` trigger on both tables inserts into a new table
  `eduexport_deletedrecord(entity, record_id, attempt_id, export_seq, deleted_at)`.
- Answer change also touches its attempt (`UPDATE … SET export_seq = nextval` of the
  parent) so attempt-level aggregates are re-sent together with answer changes.
- Tests run on SQLite: the migration ships vendor-specific SQL (PostgreSQL triggers;
  SQLite triggers with a counter table) so the suite exercises the same semantics. The CI
  PostgreSQL job runs the trigger tests on the real engine.
- Backfill: existing rows get `export_seq` in batches (off-peak, non-destructive UPDATE).

### 3.3 Protocol (contract v1.2.0, backward compatible)

- `assessment_attempts` / `question_responses`: new cursor `(export_seq)`; records gain
  optional `source_revision` (= `export_seq`). v1.1.0 clients keep working (old cursor
  remains until all consumers move).
- New dataset `invalidations`: `{attempt_key, question_key|null, reason, source_revision}`
  with reasons `cheating_flagged`, `answer_deleted`, `attempt_deleted`, `no_longer_eligible`
  (e.g. account deactivated). An attempt that stops being exportable is sent here instead
  of silently disappearing.
- `question_responses` pagination by attempt window (page attempts by `export_seq`, then
  answers `WHERE attempt_id IN page`) — removes the per-page sort of the join (R7).
- `digest` endpoint for reconciliation: per day, count + SHA-256 of sorted exportable
  attempt keys and revisions.

### 3.4 EduIntelligence side

- Canonical: optional `source_revision` (UInt64) on both datasets.
- ClickHouse migration `0006`: `ADD COLUMN IF NOT EXISTS source_revision Nullable(UInt64)`
  on bronze + silver (additive only).
- Ordering guarantee: for eduexport sources, `ingest_version` := `source_revision` when
  present, so a replayed older batch can never overwrite a newer row
  (ReplacingMergeTree keeps the highest version). Decision needed (Q3): mixing time-based
  and revision-based versions on one source is not allowed.
- `invalidations` → `warehouse/erasure.py` gains `invalidate_records()` (by attempt /
  attempt+question, batched into one mutation per table per run) + audit entry
  `records.invalidated`; gold rebuilt on the next build.
- Sync engine: `SyncState` per dataset already holds cursor/pending job; add
  `invalidations` and the weekly `digest` reconciliation (drift → alert, optional
  re-pull of the affected days).
- Idempotency: unchanged (batch checksum de-dup + natural keys + revision ordering).
  Retries: unchanged (cursor advances only after a successful import).

---

## 4. G4 design — assessment and question versioning

### 4.1 Stop the data loss first (IlmIldizi, prerequisite, independent of EduIntelligence)

- `AttemptAnswer.selected_choice`: `CASCADE` → `SET_NULL` (the stored `is_correct` keeps
  the grade). `AttemptAnswer.question`: `CASCADE` → `PROTECT`.
- `_apply_type_data_json`: update options in place (match by id), only delete options no
  answer references; never wipe options of a question that has answers.
- `question_delete_api` and import "orphan" deletes: detach / archive questions with
  answers instead of deleting (new `Question.is_archived`, default False).
- Migrations are additive or FK-behaviour changes only (Django re-creates the FK
  constraint; no data is removed).

### 4.2 Content versions (new fields — none exist today)

- `Question.content_version` (int, default 1) and `Question.content_hash` (sha256 of
  normalised body, type, options and answer key), recomputed after every save /
  option rebuild; the version increments only when the hash changes.
- `QuestionRevision(question, version, content_hash, created_at, snapshot JSON)` kept
  inside IlmIldizi (never exported; content is IP).
- `AttemptAnswer.question_version` (nullable) captured in `services/answering.py` at answer
  time; NULL for all existing rows (= "before versioning").
- `TestSet.content_version` + `Attempt.assessment_version` captured at attempt start
  (membership / order / key changes bump the test version).
- Answer-key change policy (R5): new key ⇒ new question version; historical answers keep
  their version and grade; optional explicit "re-grade" action creates M-type changes that
  G2 re-exports.

### 4.3 Contract v1.2.0 (optional fields only → minor version)

- `question_responses.question_version` (int, optional),
  `assessment_attempts.assessment_version` (int, optional).
- Labels unchanged (`q:<id>`); versions are separate fields, so `question_key` stays
  stable and v1.1.0 consumers are unaffected.

### 4.4 EduIntelligence

- Canonical optional columns; ClickHouse migration `0007`: `ADD COLUMN IF NOT EXISTS
  question_version Nullable(UInt32)` (responses) and `assessment_version` (attempts),
  bronze + silver — additive.
- Gold: item statistics must be per `(question_id, question_version)`. `question_cells`
  cannot change its ORDER BY in place, so a new `ei_gold.question_cells_v2` is created
  alongside (non-destructive); gold build writes v2; analytics read v2; v1 is kept for
  pinned/approved historical versions.
- Rasch calibration (`modules/ml`) per item version; historical NULL-version responses
  form their own "pre-versioning" item and are never pooled with later versions.
- Analytics question view: flag items whose content changed while being answered.

---

## 5. Response-time metric (review and fix)

- Definition today: monthly median per question over **measured** answers (gold), then a
  response-weighted mean of monthly medians (analytics, labelled "approx").
- Issues: weight should be the **timed** count; mean-of-medians is not a median; source
  values are client-reported, last-visit, 1 s resolution, capped at 3600 s, and 0 s → NULL.
- Plan: add `timed_responses` and a log-scale response-time histogram to gold
  `question_cells_v2`; approximate median from the merged histogram (like the score
  median); report coverage (`timed_responses / responses`) and suppress the metric below
  a minimum (e.g. 30 timed responses). Until IlmIldizi's web UI sends per-question time,
  the metric is reported as "not available" rather than shown from a tiny subset.
- IlmIldizi (optional, product decision): send per-question active time from the test
  page; store 0 as 0 when actually measured.

---

## 6. Prioritized implementation plan (after approval)

| Order | Item | Repo | Files likely to change | Migrations |
|-------|------|------|------------------------|-----------|
| 1 | **P0 data-loss fix** (R1) | IlmIldizi | `tests_app/models.py`, `teacher/api.py` (`_apply_type_data_json`, `question_delete_api`), `tests_app/management/commands/import_{dtm_pdf,mcq_test,qa_test}.py`, `panel/api.py` (if it edits options), tests | `tests_app/00NN_answer_fk_protect` (FK on_delete), `00NN_question_is_archived` (AddField) |
| 2 | G2 source change tracking (R2, R3) | IlmIldizi | `eduexport/migrations/0002_change_seq.py` (RunSQL per vendor), `eduexport/models.py` (`DeletedRecord`), `eduexport/export.py` (seq cursor, attempt-window responses, invalidations, digest), `eduexport/views.py`, tests | `eduexport/0002` (sequence, columns, triggers, table), backfill command |
| 3 | G2 consumer | EduIntelligence | `warehouse/canonical.py`, `warehouse/migrations/0006_source_revision.sql`, `ingestion/pipeline.py` (ingest_version from revision), `warehouse/erasure.py` (`invalidate_records`), `sync/engine.py`, `sync/client.py`, `sync/simulator.py`, `data/contracts/ilmildizi/*.v1.2.0.yaml`, tests | CH `0006` (ADD COLUMN) |
| 4 | G4 source versions (R4, R5) | IlmIldizi | `tests_app/models.py`, `tests_app/services/answering.py`, `teacher/api.py`, attempt start in `tests_app/api.py`, `eduexport/export.py`, tests | `tests_app/00NN_content_versions` (AddField ×4 + `QuestionRevision`) |
| 5 | G4 consumer | EduIntelligence | `warehouse/canonical.py`, `warehouse/migrations/0007_versions.sql`, `0008_question_cells_v2.sql`, `warehouse/gold.py`, `analytics/service.py`, `ml/service.py` (per-version calibration), `semantic/registry.py` (metric versions bumped), contracts v1.2.0, tests | CH `0007` (ADD COLUMN), `0008` (new table) |
| 6 | Response-time metric (R6) | EduIntelligence | `warehouse/gold.py`, `analytics/service.py`, `semantic/registry.py`, docs | part of `0008` |
| 7 | Performance (R7–R9) | both | erasure batching, eduexport attempt-window paging (in 2), gold incremental by affected months (later) | none |

Each step: synthetic tests only, both full suites, no production access, separate PR.

## 7. Decisions needed from the owner

| # | Question |
|---|----------|
| Q1 | Approve fixing R1 in IlmIldizi first (it loses student history today, regardless of EduIntelligence)? |
| Q2 | Accept PostgreSQL triggers in IlmIldizi (option C), or prefer the app-level option A/B with its gaps? |
| Q3 | For eduexport sources, use `source_revision` as the ClickHouse version (no mixing with time-based versions)? |
| Q4 | Answer-key change policy: new question version (recommended) or re-grade history? |
| Q5 | Should the IlmIldizi test page start sending per-question time (product change)? |

## 8. Unknowns

- Production row counts and growth (no production access) → ClickHouse sizing is
  extrapolated from local synthetic data only.
- How often teachers edit or delete questions that already have answers (R1 impact).
- Share of non-NULL `time_spent_sec` in production.
- Whether every TestSet / Question delete path (incl. Django admin) respects
  `has_attempts`.
- PostgreSQL version on the server (triggers and sequences work on all supported versions).
