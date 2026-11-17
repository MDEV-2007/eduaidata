-- Warehouse layers (docs/ARCHITECTURE.md section 2.1). Tables are added in Phase 2.
-- bronze: quarantine, never readable by analytics roles or EduAPI.
-- silver: validated, canonical, pseudonymous rows.
-- gold:   aggregated, small-cell-suppressed datasets.
CREATE DATABASE IF NOT EXISTS ei_bronze COMMENT 'Quarantine: contract-valid rows pending privacy and quality review';
CREATE DATABASE IF NOT EXISTS ei_silver COMMENT 'Validated canonical rows; restricted access';
CREATE DATABASE IF NOT EXISTS ei_gold COMMENT 'Aggregated, suppressed datasets for analytics and EduAPI';
