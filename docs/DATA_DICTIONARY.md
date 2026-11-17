# Data Dictionary

Status: Draft (Phase 0). These are EduIntelligence's **canonical** datasets. They are
source-agnostic. How a specific source maps into them is defined in that source's data
contract, not here. No IlmIldizi field names are assumed.

Class codes: see [DATA_GOVERNANCE.md §1](DATA_GOVERNANCE.md#1-classification).
Layer: S = Silver, G = Gold.

## Common columns (every warehouse table)

| Field | Type | Class | Description |
|-------|------|-------|-------------|
| `organization_id` | UUID | P1 | Owning tenant |
| `source_id` | UUID | P1 | Data source registry ID |
| `dataset_version` | UInt32 | P1 | Dataset version that produced the row |
| `import_job_id` | UUID | P1 | Lineage to ingestion job (S only) |
| `is_synthetic` | Bool | P1 | True for generated data |
| `ingested_at` | DateTime | P1 | Load time (UTC) |

## Reference dimensions

| Dataset | Fields | Class |
|---------|--------|-------|
| `dim_subject` | `subject_id` (UUID), `source_subject_key` (String), `name` (String), `name_locale` | P0 |
| `dim_topic` | `topic_id`, `subject_id`, `source_topic_key`, `name`, `parent_topic_id` | P0 |
| `dim_grade_level` | `grade_level` (UInt8 0–12; 0 = unspecified/adult), `label` | P0 |
| `dim_question` | `question_id`, `subject_id`, `topic_id`, `grade_level`, `question_type` (enum), `option_count` | P1 |

Question text and answer keys are **not** in the warehouse. If needed later they live in a
separate access-controlled store (class P2).

## 1. Assessment attempts (S)

Row per learner attempt. Pseudonymous; never exposed row-level outside Silver.

| Field | Type | Class | Notes |
|-------|------|-------|-------|
| `attempt_id` | UUID | P1 | Deterministic: UUIDv5(source_id, source_attempt_key) |
| `learner_pseudonym` | FixedString(64) | P3 | Source-side HMAC; nullable if source sends aggregates only |
| `assessment_id` | UUID | P1 | |
| `subject_id` | UUID | P0 | |
| `grade_level` | UInt8 | P0 | |
| `assessment_type` | Enum | P0 | `practice`, `mock`, `exam`, `diagnostic`, `other` |
| `assessment_date` | Date | P1 | Date only, no time |
| `question_count` | UInt16 | P1 | |
| `correct_count` | UInt16 | P1 | |
| `incorrect_count` | UInt16 | P1 | |
| `unanswered_count` | UInt16 | P1 | `correct + incorrect + unanswered = question_count` |
| `total_score` | Float32 | P1 | Source scale |
| `normalized_score` | Float32 | P1 | 0–100 |
| `completion_duration_s` | UInt32 | P1 | Seconds; capped at 6 h |
| `age_band` | Enum | P3 | Optional: `<12`, `12-14`, `15-17`, `18-24`, `25+` |
| `region_code` | LowCardinality(String) | P3 | Optional: region level only |

## 2. Question responses (S)

Row per answered item. Feeds IRT and question intelligence.

| Field | Type | Class |
|-------|------|-------|
| `attempt_id` | UUID | P1 |
| `question_id` | UUID | P1 |
| `subject_id` | UUID | P0 |
| `topic_id` | Nullable(UUID) | P0 |
| `learner_pseudonym` | Nullable(String), 64 hex | P3 |
| `is_correct` | Nullable(Bool) | P1 (null = unanswered) |
| `response_time_ms` | UInt32 | P1 |
| `response_date` | Date | P1 |

## 3. Question intelligence (G)

| Field | Type | Description |
|-------|------|-------------|
| `question_id`, `subject_id`, `topic_id`, `grade_level` | | |
| `response_count` | UInt32 | |
| `correct_response_rate` | Float32 | |
| `incorrect_response_rate` | Float32 | |
| `unanswered_rate` | Float32 | |
| `discrimination_index` | Nullable(Float32) | Point-biserial; null if `response_count < 50` |
| `average_response_time_ms` | UInt32 | Median preferred; trimmed mean fallback |
| `difficulty_level` | Nullable(Float32) | IRT b-parameter when calibrated |
| `calibration_status` | Enum | `uncalibrated`, `insufficient_data`, `calibrated`, `flagged` |
| `period` | Date | Month start |

## 4. Student performance (G)

Aggregated; no learner key.

| Field | Type |
|-------|------|
| `subject_id`, `grade_level`, `assessment_period` (Date, month) | |
| `sample_size` | Nullable(UInt32) — attempts; null when suppressed |
| `average_score`, `median_score` | Float32 |
| `score_distribution` | Array(UInt32) — 10 buckets of normalized score |
| `improvement_rate` | Nullable(Float32) — vs previous period, same cohort definition |
| `ci_low`, `ci_high` | Float32 — 95 % CI of mean |
| `suppressed` | Bool — true if `sample_size < k` |

## 5. Learning behavior (G)

| Field | Type |
|-------|------|
| `subject_id`, `topic_id`, `learning_period` (Date, week) | |
| `study_session_count` | UInt32 |
| `average_session_duration_s` | UInt32 |
| `completion_rate` | Float32 |
| `revision_frequency` | Float32 — revisits per learner |
| `aggregated_error_rate` | Float32 |
| `learner_count` | UInt32 — for suppression |
| `suppressed` | Bool |

Individual-level behavior tracking is out of scope without a separate legal basis.

## 6. Dataset metadata (PostgreSQL)

| Field | Type |
|-------|------|
| `dataset_id` | UUID |
| `name`, `description` | text |
| `version` | int |
| `schema_version` | text (semver) |
| `layer` | enum `bronze`/`silver`/`gold` |
| `source_ids` | UUID[] |
| `created_at`, `processed_at` | timestamptz |
| `row_count` | bigint |
| `quality_score` | numeric(5,2) |
| `privacy_status` | enum `pending_review`, `approved`, `rejected`, `stale` |
| `lineage` | jsonb (parents, jobs, code SHA) |
| `retention_policy_id` | FK |
| `is_synthetic` | bool |
