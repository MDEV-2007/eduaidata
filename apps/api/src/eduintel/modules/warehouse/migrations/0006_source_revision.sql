-- eduexport v1.2.0 (G2): the source's change sequence per row. Additive only.
ALTER TABLE ei_bronze.assessment_attempts ADD COLUMN IF NOT EXISTS source_revision Nullable(UInt64);
ALTER TABLE ei_silver.assessment_attempts ADD COLUMN IF NOT EXISTS source_revision Nullable(UInt64);
ALTER TABLE ei_bronze.question_responses ADD COLUMN IF NOT EXISTS source_revision Nullable(UInt64);
ALTER TABLE ei_silver.question_responses ADD COLUMN IF NOT EXISTS source_revision Nullable(UInt64);
