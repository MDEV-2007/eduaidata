-- Distinct learners per non-suppressed gold cell (NULL when suppressed or built before
-- this migration). EduAPI uses it to apply its stricter threshold (k >= 20) on top of
-- the gold build threshold. Cells without a value are excluded from EduAPI.
ALTER TABLE ei_gold.performance_cells ADD COLUMN IF NOT EXISTS learners Nullable(UInt32) AFTER suppressed;
ALTER TABLE ei_gold.assessment_cells ADD COLUMN IF NOT EXISTS learners Nullable(UInt32) AFTER suppressed;
ALTER TABLE ei_gold.topic_cells ADD COLUMN IF NOT EXISTS learners Nullable(UInt32) AFTER suppressed;
ALTER TABLE ei_gold.question_cells ADD COLUMN IF NOT EXISTS learners Nullable(UInt32) AFTER suppressed;
