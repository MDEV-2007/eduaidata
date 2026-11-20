-- Distinct active learners per month and over the whole range, per gold build
-- (all subjects, grades and assessment types). The row with period = 1970-01-01 is the
-- whole range. Suppressed (below k learners) rows keep their key and nothing else.
CREATE TABLE IF NOT EXISTS ei_gold.activity_cells
(
    organization_id UUID,
    is_synthetic Bool,
    dataset_version UInt32,
    period Date,
    suppressed Bool,
    learners Nullable(UInt32),
    attempts Nullable(UInt32),
    built_at DateTime64(3, 'UTC')
)
ENGINE = MergeTree
ORDER BY (organization_id, is_synthetic, dataset_version, period);
