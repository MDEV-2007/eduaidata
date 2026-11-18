# Analytics Compatibility Audit (extratask.md §2.3)

Source: read-only reading of the IlmIldizi source code (2026-11-18). No IlmIldizi database
or production system was accessed. Classes: **verified** (seen in code), **existing
without API access** (exists in IlmIldizi but not reachable by EduIntelligence), **missing**,
**unknown** (needs the owner or real data).

## Answers to the 12 audit questions

| # | Question | Finding | Class |
|---|----------|---------|-------|
| 1 | Which analytics endpoints exist? | Admin panel `/api/panel/` (dashboard, subjects, subject detail, mocks + exports, anti-cheat, finance, marketing analytics, hardest questions); learner analytics `/api/analytics/` (dashboard, predicted score, score history, growth, business KPIs). All require panel/JWT sessions of IlmIldizi users. | existing without API access |
| 2 | Which data can be retrieved through APIs? | Only through `eduexport` (branch `feat/eduexport`, disabled until configured): completed attempts, per-question answers, labels, deletions. | verified (synthetic tests) |
| 3 | Which metrics does IlmIldizi calculate? | Attempt counts, average scores, completion and pass rates, correct/incorrect/skipped distributions, subject performance, difficult questions, retention groups, mock participation, rankings, `Attempt.rasch_score`, predicted score. | verified (code) |
| 4 | Which can be recalculated from records? | Attempts, completed tests, averages, correct/incorrect/skipped, subject/topic correct rates, question difficulty and discrimination — all from `assessment_attempts` + `question_responses`. Not: registrations, retention groups and rankings (need account and activity data not in the contract), predicted score (IlmIldizi model). | verified (contract) |
| 5 | Are historical attempts preserved? | Yes, until the profile is deleted. Self-service deletion anonymises the account and keeps attempts; a hard `Profile` delete CASCADE-deletes them. `eduexport` emits tombstones for both. | verified |
| 6 | Are individual question-answer events preserved? | Yes: `AttemptAnswer` (is_correct, selected choice, answered_at, time_spent_sec). | verified |
| 7 | Are question and test versions tracked? | No. `Question` has no timestamps or versions; `TestSet` has `updated_at` only. Edits change statistics silently (gap G4). | missing |
| 8 | Are answer timestamps and durations stored? | `answered_at` and `time_spent_sec` exist but are nullable; exported as `null` when unknown (gap G1, resolved in v1.1.0). Attempt duration from `started_at`/`completed_at`. | verified (partial) |
| 9 | Do stable source identifiers exist? | Integer primary keys for Attempt, AttemptAnswer, Question, TestSet, Subject, Topic; exported as `att:`, `q:`, `test:`, `subj:`, `topic:` keys and turned into UUIDv5 in EduIntelligence. | verified |
| 10 | Is incremental sync possible? | Yes for completed attempts via the `(completed_at, id)` cursor. Changes after completion are not detected (no `updated_at`, gap G2). | verified (partial) |
| 11 | Which identifiers can be pseudonymised? | `Profile.pk` via HMAC-SHA256 at the source. Direct identifiers (Telegram id/username, Google id, email, names, avatar) and quasi-identifiers (region, school) are not exported. | verified |
| 12 | Which required data is unavailable? | Grade level (not stored), learner age, reliable response times for all answers, content versions, consent/legal basis records for analytics. | missing |

## Consequences

- EduIntelligence does **not** rebuild IlmIldizi dashboards (non-duplication rule §2.1);
  it uses the records for psychometrics, longitudinal and topic analysis and the
  Analytics Assistant.
- Metric validation against IlmIldizi figures (§5.1) needs real data and is therefore
  blocked on the legal gate; the comparable metrics are those in row 4.
- Decisions for the owner: gaps G2, G4 and the legal questions in
  [ILMILDIZI_EDUEXPORT_CONTRACT.md](ILMILDIZI_EDUEXPORT_CONTRACT.md) §5.
