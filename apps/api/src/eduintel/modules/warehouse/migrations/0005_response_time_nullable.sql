-- Response time is optional (eduexport contract gap G1): an unknown time is NULL, not 0,
-- so medians are computed only over answers whose time was actually measured.
ALTER TABLE ei_bronze.question_responses MODIFY COLUMN response_time_ms Nullable(UInt32);
ALTER TABLE ei_silver.question_responses MODIFY COLUMN response_time_ms Nullable(UInt32);
