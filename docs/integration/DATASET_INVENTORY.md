# Dataset and field inventory

Classes ([../DATA_GOVERNANCE.md](../DATA_GOVERNANCE.md)): P0 public, P1 internal, P2 confidential,
P3 personal. A pseudonym is **personal data** (P3): pseudonymization is not anonymization.

## Exported (v1.5.0)

### assessment_attempts — one row per completed, eligible attempt

| Field | Type | Req | Class | Why needed |
|---|---|---|---|---|
| attempt_key | string | yes | P1 | identity, dedup, deletions |
| learner_pseudonym | string (HMAC of profile id, source-side secret) | no | P3 | per-learner models (Rasch ability, outcome prediction); never in gold rows |
| assessment_key, subject_key | string | yes | P1/P0 | grouping |
| grade_level | integer (always 0: not stored at source) | yes | P0 | reserved |
| assessment_type | string | yes | P0 | practice/mock split |
| assessment_date | date | yes | P1 | time series (date only) |
| question_count, correct_count, incorrect_count, unanswered_count | integer | yes | P1 | scores, missing answers |
| total_score, normalized_score | number | yes | P1 | outcomes |
| completion_duration_s | integer (0–21600) | yes | P1 | speed analytics |
| assessment_version | integer | no | P0 | content versioning |
| source_revision | integer (changes mode) | no | P1 | ordering of corrections |

### question_responses — one row per answered item of an exported attempt

attempt_key, question_key (P1); subject_key, topic_key (P0); learner_pseudonym (P3);
is_correct (P1, null for AI-graded); response_time_ms (P1, null if not measured);
response_date (P1); question_version (P0); source_revision (P1, changes mode).
Answer text is **not** exported.

### labels, deletions, invalidations, change_head

labels: `kind`, `key`, `label` (subject/topic/test names; questions get a neutral label, never
their text). deletions: `learner_pseudonym`, `deleted_at`. invalidations: keys, `reason`,
`source_revision`. change_head: `source_revision`.

## Never exported

Names, usernames, Telegram ids/handles, phone numbers, e-mail addresses, region, school,
birth date, passwords/tokens/sessions, private messages, payment data, answer text, question
text and answer keys, teacher accounts, unfinished or cheating-flagged attempts, deactivated
accounts. IlmIldizi tests assert several of these strings never appear in any page.

## Candidate datasets evaluated and **not** added

| Candidate | Decision | Reason |
|---|---|---|
| A. Student profile (registration date, status, region, level) | not exported | No current analytics use case needs it; region is P3 and identifying in small groups. |
| B. Learning activity (non-test activity, durations) | not exported | No model or dashboard uses it yet. |
| D. Progress (XP, coins, streaks, milestones) | not exported | Gamification state, not an educational measurement; no approved use case. |
| E. Engagement (sessions, daily activity, feature usage) | not exported | Behavioural tracking of (often minor) learners; needs its own legal basis and purpose. |

Adding any of them requires: a documented analytics purpose, data-owner approval, a new
contract version on both sides, field-level classification and an updated DPIA. Data
minimization is the default ([PRIVACY_AND_GOVERNANCE.md](PRIVACY_AND_GOVERNANCE.md)).
