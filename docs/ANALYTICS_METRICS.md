# EduAnalytics — Metric Definitions

Every number shown by EduAnalytics comes from the **published gold version** of one
organization: the newest `assessment_analytics` dataset version with privacy status
`approved` (Datasets page). A newer build stays invisible until it is approved. Synthetic
and real data are separate datasets and are never combined (`synthetic` query flag).

Code: `apps/api/src/eduintel/modules/warehouse/gold.py` (cells),
`modules/analytics/metrics.py` (formulas), `modules/analytics/service.py` (queries).

## 1. Gold cells

| Table | Grain (one row per) | Measures |
|-------|---------------------|----------|
| `performance_cells` | subject × grade × assessment type × month | attempts, Σscore, Σscore², questions presented, unanswered, 10-bucket score histogram |
| `assessment_cells` | assessment × month | same as above + Σduration |
| `topic_cells` | subject × topic × grade × assessment type × month | responses, correct, incorrect, unanswered |
| `question_cells` | question × month | responses, correct, incorrect, unanswered, median response time, discrimination |

**Suppression.** A cell describing fewer than *k* learners (`EI_GOLD_MIN_CELL_SIZE`,
default 10; attempts are counted instead when a source sends no pseudonyms) keeps its key
and nothing else. Suppressed cells are **excluded from every aggregate**, so no total can
be differenced against another to recover them. Each response reports
`suppression = {cells, suppressed}` for the rows in scope.

Measures are additive, so any filter combination is answered by summing cells; exact
medians are not additive (see approximate median below).

## 2. Formulas

`n` = Σ attempts, `S` = Σ normalized score, `Q` = Σ score², all over non-suppressed cells.

| Metric | Formula | Source |
|--------|---------|--------|
| Total assessment attempts | `n` | performance_cells |
| Assessments | distinct `assessment_id` with a non-suppressed cell | assessment_cells |
| Total processed records | Σ `accepted_rows` of completed / partially completed import jobs | PostgreSQL `import_jobs` |
| Subjects covered | distinct `subject_id` in non-suppressed cells | performance_cells |
| Topics analyzed | distinct non-null `topic_id` in non-suppressed cells | topic_cells |
| Average performance | `S / n` (normalized 0–100) | performance_cells |
| Standard deviation | `sqrt((Q − S²/n) / (n − 1))` | performance_cells |
| 95 % CI of the mean | `mean ± 1.96 · sd / sqrt(n)`, clipped to 0–100 | performance_cells |
| Median performance (approx.) | linear interpolation inside the 10-point histogram bucket that holds the 50th percentile; error ≤ 5 points | performance_cells |
| Assessment completion rate | `1 − Σ unanswered / Σ questions presented` | performance_cells |
| Data quality score | `100 · Σ accepted_rows / Σ total_rows` over successful imports | `import_jobs` |
| Data freshness | latest `finished_at` of a successful import; gold `built_at`; flag when a newer version awaits review | `import_jobs`, gold |
| Improvement (subject) | `(mean_last − mean_prev) / mean_prev` over the last two months with data | performance_cells |
| Topic correct rate | `Σ correct / Σ responses` | topic_cells |
| Topic completion rate | `1 − Σ unanswered / Σ responses` | topic_cells |
| Strong / weak topic | correct rate ≥ mean of topic rates + 0.05 → strong; ≤ mean − 0.05 → weak | topic_cells |
| Common mistakes | the 3 questions of a topic with the highest incorrect rate (the chosen wrong option is not collected) | question_cells |
| Question correct rate | `Σ correct / Σ responses` | question_cells |
| Response time (approx.) | response-weighted mean of monthly medians | question_cells |
| Discrimination index | item-total point-biserial correlation, uncorrected, from ≥ 50 responses per month; response-weighted mean across months | question_cells |
| Question flags | `too_easy` > 0.95 correct, `too_hard` < 0.20 correct, `low_discrimination` < 0.20 | question_cells |
| Assessment difficulty index | classical p-value `mean / 100` (higher = easier) | assessment_cells |

## 3. Trends

Granularity `month`, `quarter` or `year` (cells are monthly; daily and weekly trends would
put almost every cell under *k* and are not offered). A trend is returned only when at
least **3 periods** have data (`sufficient_history`); otherwise `points` is empty.

## 4. Filters

| Filter | performance | assessments | topics | questions |
|--------|:-:|:-:|:-:|:-:|
| Date range (months) | ✓ | ✓ | ✓ | ✓ |
| Subject | ✓ | ✓ | ✓ | ✓ |
| Grade | ✓ | | ✓ | |
| Assessment type | ✓ | ✓ | ✓ | |
| Topic | | | ✓ | ✓ |
| Organization | required; limited to organizations where the user holds `gold:read` | | | |

Filters a view cannot honour are listed in `ignored_filters` in the response instead of
being silently dropped.

## 5. Export

`GET /api/v1/analytics/export.csv?view=subjects|topics|questions|assessments|trends`
exports the same approved, suppressed aggregates. Every export is written to the audit log.
Synthetic exports start with a `# SYNTHETIC DATA` line and carry `synthetic` in the file
name. Cells beginning with `= + - @` are prefixed with `'` to stop spreadsheet formula
injection.


## 6. Question content versions and response time (G4, G1)

Since ClickHouse migration `0007`, question statistics come from `ei_gold.question_cells_v2`
(one item per question **content version**; version 0 = answered before versioning). A
question edited while being answered appears once per version, labelled `(vN)`, with
`content_changed = true`; Rasch calibration uses the same items. Older approved gold
versions without v2 rows fall back to `question_cells`.

Rule (ADR 0012): a change of content or answer key is a new item; versions — including
version 0 and version 1 of an unchanged question — are kept apart and never merged
automatically. Minimum-sample suppression applies per version.

Response time: only answers with a measured time count (unknown = NULL, never 0). Gold keeps
the timed-answer count and a 10-bucket log-scale histogram (bounds 2, 5, 10, 20, 40, 60, 120,
300, 600 s); the reported median is interpolated in the merged histogram and is shown only
from 30 timed answers (`timed_share` reports coverage).
