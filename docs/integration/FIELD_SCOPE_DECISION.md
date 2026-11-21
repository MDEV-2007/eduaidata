# EduExport field scope — data owner decision and field review

Source of the decision: the founder (IlmIldizi data owner), in the working session of
2026-11-21. This records the data owner's scope; it is **not** a legal opinion, DPA or consent
model (those remain open, see `REAL_DATA_INTEGRATION_RUNBOOK.md` §2).

## Decision

Allowed: real test results and scores; attempt counts; results by subject and topic;
correct/incorrect statistics; test duration; mock exam results; learning progress over time;
aggregate statistics.

Forbidden: full name; phone and email; address and other contact data; passwords, tokens and
authentication data; anything else that directly identifies a learner. A learner id only if
needed and checked to be non-identifying; a pseudonymous id can still allow re-identification.

## Field review (IlmIldizi `backend/eduexport/export.py` `FIELDS`, main `0653503`)

| Dataset.field | Content | Needed for | Verdict |
|---|---|---|---|
| attempts.attempt_key | was `att:<database id>` | dedup, joining responses | **Changed** to `att:` + HMAC(secret, attempt id)[:32] (branch `fix/eduexport-opaque-attempt-key`): the raw id could be joined back to the learner by anyone with IlmIldizi database access |
| attempts.learner_pseudonym, responses.learner_pseudonym, deletions.learner_pseudonym | HMAC-SHA256(profile id) with a server-only secret | active learners, progress over time, deletions | Keep. Not reversible without the secret, which stays on IlmIldizi. Residual risk: rows of one pseudonym can be linked inside EduIntelligence silver; dashboards only show gold cells with k ≥ 10; `ml_engineer` can read approved silver (restrict that role to need) |
| attempts.assessment_key / subject_key, responses.question_key / topic_key | `test:<id>`, `subj:<id>`, `q:<id>`, `topic:<id>` (content ids, not people) | grouping | Keep |
| attempts.grade_level | always 0 (IlmIldizi stores no grade) | — | Keep (constant) |
| attempts.assessment_type | `practice` / `mock` | mock results | Keep |
| attempts.assessment_date, responses.response_date | local calendar date (no time) | trends | Keep (day granularity) |
| attempts.question_count, correct_count, incorrect_count, unanswered_count, total_score, normalized_score | numbers | results, correctness | Keep |
| attempts.completion_duration_s, responses.response_time_ms | capped durations | duration | Keep |
| responses.is_correct | boolean | correctness | Keep |
| assessment_version, question_version | content revision | versioning | Keep |
| labels.label (kind subject/topic/assessment/question) | subject name, topic title, **test title**, neutral `"<subject> Q<id>"` for questions (no question text) | readable dashboard | Keep subjects/topics/questions. **Review assessment titles**: teacher-created test titles are free text and could contain a person's name; the probe's PII scan catches emails/phones, not names |
| invalidations.reason | enumerated (`answer_deleted`, `attempt_deleted`, `cheating_flagged`, `not_completed`, `not_eligible`) | data corrections | Keep |
| deletions.deleted_at | date of erasure | right to erasure | Keep |

No field carries a name, phone, email, address, password, token or other direct identifier.
EduIntelligence additionally rejects any field outside the contract and requires `age_band` and
`region_code` to be empty for this source (probe and import).

## Open before the first probe

1. Deploy the opaque `attempt_key` to IlmIldizi before any export key is created (no data has
   been exported yet, so no key migration is needed).
2. Owner check of assessment titles for personal names (one query on IlmIldizi, counts only).
3. Legal basis, consent model, DPA, privacy notice; second approver; IP decision.
