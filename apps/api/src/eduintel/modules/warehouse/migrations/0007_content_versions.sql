-- eduexport v1.3.0 (G4): content versions, plus a versioned question gold table that also
-- carries the response-time distribution (G1/R6). Additive only: question_cells (v1) is
-- kept for gold versions built before this migration.
ALTER TABLE ei_bronze.question_responses ADD COLUMN IF NOT EXISTS question_version Nullable(UInt32);
ALTER TABLE ei_silver.question_responses ADD COLUMN IF NOT EXISTS question_version Nullable(UInt32);
ALTER TABLE ei_bronze.assessment_attempts ADD COLUMN IF NOT EXISTS assessment_version Nullable(UInt32);
ALTER TABLE ei_silver.assessment_attempts ADD COLUMN IF NOT EXISTS assessment_version Nullable(UInt32);

CREATE TABLE IF NOT EXISTS ei_gold.question_cells_v2
(
    organization_id UUID,
    is_synthetic Bool,
    dataset_version UInt32,
    question_id UUID,
    question_version UInt32,
    subject_id UUID,
    topic_id Nullable(UUID),
    period Date,
    suppressed Bool,
    learners Nullable(UInt32),
    responses Nullable(UInt32),
    correct Nullable(UInt32),
    incorrect Nullable(UInt32),
    unanswered Nullable(UInt32),
    timed_responses Nullable(UInt32),
    response_time_buckets Array(UInt32),
    median_response_time_ms Nullable(UInt32),
    discrimination_index Nullable(Float32),
    built_at DateTime64(3, 'UTC')
)
ENGINE = MergeTree
ORDER BY (organization_id, is_synthetic, dataset_version, subject_id, question_id, question_version, period);
