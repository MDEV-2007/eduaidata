-- EduAnalytics gold (docs/ANALYTICS_METRICS.md).
-- Gold now keeps rows per dataset_version so the last *approved* build stays published
-- while a newer build awaits review. Cells store additive measures (counts, sums, buckets)
-- so the API can re-aggregate across filters without touching silver.
-- Suppressed cells (fewer than k learners) keep only their key: every measure is NULL/empty
-- and they are excluded from every aggregate, so totals cannot be differenced to recover them.
-- The Phase 2 gold tables are derived data, rebuilt by the next import; dropping is safe.
DROP TABLE IF EXISTS ei_gold.student_performance;
DROP TABLE IF EXISTS ei_gold.question_intelligence;

CREATE TABLE IF NOT EXISTS ei_gold.performance_cells
(
    organization_id UUID,
    is_synthetic Bool,
    dataset_version UInt32,
    subject_id UUID,
    grade_level UInt8,
    assessment_type LowCardinality(String),
    period Date,
    suppressed Bool,
    attempts Nullable(UInt32),
    score_sum Nullable(Float64),
    score_sq_sum Nullable(Float64),
    questions_total Nullable(UInt64),
    unanswered_total Nullable(UInt64),
    score_buckets Array(UInt32),
    built_at DateTime64(3, 'UTC')
)
ENGINE = MergeTree
ORDER BY (organization_id, is_synthetic, dataset_version, subject_id, period, grade_level, assessment_type);

CREATE TABLE IF NOT EXISTS ei_gold.assessment_cells
(
    organization_id UUID,
    is_synthetic Bool,
    dataset_version UInt32,
    assessment_id UUID,
    subject_id UUID,
    assessment_type LowCardinality(String),
    period Date,
    suppressed Bool,
    attempts Nullable(UInt32),
    score_sum Nullable(Float64),
    score_sq_sum Nullable(Float64),
    questions_total Nullable(UInt64),
    unanswered_total Nullable(UInt64),
    duration_sum Nullable(Float64),
    score_buckets Array(UInt32),
    built_at DateTime64(3, 'UTC')
)
ENGINE = MergeTree
ORDER BY (organization_id, is_synthetic, dataset_version, subject_id, assessment_id, period);

CREATE TABLE IF NOT EXISTS ei_gold.topic_cells
(
    organization_id UUID,
    is_synthetic Bool,
    dataset_version UInt32,
    subject_id UUID,
    topic_id Nullable(UUID),
    grade_level UInt8,
    assessment_type LowCardinality(String),
    period Date,
    suppressed Bool,
    responses Nullable(UInt32),
    correct Nullable(UInt32),
    incorrect Nullable(UInt32),
    unanswered Nullable(UInt32),
    built_at DateTime64(3, 'UTC')
)
ENGINE = MergeTree
ORDER BY (organization_id, is_synthetic, dataset_version, subject_id, period, grade_level, assessment_type);

CREATE TABLE IF NOT EXISTS ei_gold.question_cells
(
    organization_id UUID,
    is_synthetic Bool,
    dataset_version UInt32,
    question_id UUID,
    subject_id UUID,
    topic_id Nullable(UUID),
    period Date,
    suppressed Bool,
    responses Nullable(UInt32),
    correct Nullable(UInt32),
    incorrect Nullable(UInt32),
    unanswered Nullable(UInt32),
    median_response_time_ms Nullable(UInt32),
    discrimination_index Nullable(Float32),
    built_at DateTime64(3, 'UTC')
)
ENGINE = MergeTree
ORDER BY (organization_id, is_synthetic, dataset_version, subject_id, question_id, period);
