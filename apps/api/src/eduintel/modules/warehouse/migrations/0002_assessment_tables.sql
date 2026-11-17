-- Canonical datasets: docs/DATA_DICTIONARY.md sections 1-4.
-- Bronze: quarantine per import job, dropped after 30 days by TTL.
-- Silver: ReplacingMergeTree on the natural key, last import wins (ingest_version).
--         Sorted by tenant first: every query is organization-scoped.
-- Gold:   rebuilt per organization by the aggregation step, small cells suppressed.

CREATE TABLE IF NOT EXISTS ei_bronze.assessment_attempts
(
    organization_id UUID,
    source_id UUID,
    import_job_id UUID,
    is_synthetic Bool,
    ingested_at DateTime64(3, 'UTC'),
    ingest_version UInt64,
    attempt_id UUID,
    learner_pseudonym Nullable(String),
    assessment_id UUID,
    subject_id UUID,
    grade_level UInt8,
    assessment_type LowCardinality(String),
    assessment_date Date,
    question_count UInt16,
    correct_count UInt16,
    incorrect_count UInt16,
    unanswered_count UInt16,
    total_score Float32,
    normalized_score Float32,
    completion_duration_s UInt32,
    age_band LowCardinality(Nullable(String)),
    region_code LowCardinality(Nullable(String))
)
ENGINE = MergeTree
PARTITION BY toYYYYMMDD(ingested_at)
ORDER BY (import_job_id, attempt_id)
TTL toDateTime(ingested_at) + INTERVAL 30 DAY DELETE;

CREATE TABLE IF NOT EXISTS ei_silver.assessment_attempts AS ei_bronze.assessment_attempts
ENGINE = ReplacingMergeTree(ingest_version)
PARTITION BY toYYYYMM(assessment_date)
ORDER BY (organization_id, source_id, attempt_id)
TTL assessment_date + INTERVAL 24 MONTH DELETE;

CREATE TABLE IF NOT EXISTS ei_bronze.question_responses
(
    organization_id UUID,
    source_id UUID,
    import_job_id UUID,
    is_synthetic Bool,
    ingested_at DateTime64(3, 'UTC'),
    ingest_version UInt64,
    attempt_id UUID,
    question_id UUID,
    subject_id UUID,
    topic_id Nullable(UUID),
    learner_pseudonym Nullable(String),
    is_correct Nullable(Bool),
    response_time_ms UInt32,
    response_date Date
)
ENGINE = MergeTree
PARTITION BY toYYYYMMDD(ingested_at)
ORDER BY (import_job_id, attempt_id, question_id)
TTL toDateTime(ingested_at) + INTERVAL 30 DAY DELETE;

CREATE TABLE IF NOT EXISTS ei_silver.question_responses AS ei_bronze.question_responses
ENGINE = ReplacingMergeTree(ingest_version)
PARTITION BY toYYYYMM(response_date)
ORDER BY (organization_id, source_id, attempt_id, question_id)
TTL response_date + INTERVAL 24 MONTH DELETE;

CREATE TABLE IF NOT EXISTS ei_gold.student_performance
(
    organization_id UUID,
    is_synthetic Bool,
    subject_id UUID,
    grade_level UInt8,
    assessment_period Date,
    suppressed Bool,
    sample_size Nullable(UInt32),
    average_score Nullable(Float32),
    median_score Nullable(Float32),
    score_distribution Array(UInt32),
    improvement_rate Nullable(Float32),
    ci_low Nullable(Float32),
    ci_high Nullable(Float32),
    dataset_version UInt32,
    built_at DateTime64(3, 'UTC')
)
ENGINE = MergeTree
ORDER BY (organization_id, is_synthetic, subject_id, grade_level, assessment_period);

CREATE TABLE IF NOT EXISTS ei_gold.question_intelligence
(
    organization_id UUID,
    is_synthetic Bool,
    question_id UUID,
    subject_id UUID,
    topic_id Nullable(UUID),
    period Date,
    suppressed Bool,
    response_count Nullable(UInt32),
    correct_response_rate Nullable(Float32),
    incorrect_response_rate Nullable(Float32),
    unanswered_rate Nullable(Float32),
    discrimination_index Nullable(Float32),
    median_response_time_ms Nullable(UInt32),
    calibration_status LowCardinality(String),
    dataset_version UInt32,
    built_at DateTime64(3, 'UTC')
)
ENGINE = MergeTree
ORDER BY (organization_id, is_synthetic, subject_id, question_id, period);
