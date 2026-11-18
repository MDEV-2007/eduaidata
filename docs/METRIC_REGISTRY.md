# Metric Registry

Generated from `apps/api/src/eduintel/modules/semantic/registry.py` by
`eduintel metrics-doc`. Do not edit by hand.
Concepts: [SEMANTIC_LAYER.md](SEMANTIC_LAYER.md).

| ID | v | Name | Kind | Counts | Formula | Source | Min sample |
|----|---|------|------|--------|---------|--------|------------|
| `attempts.total` | 1 | Assessment attempts | measured | assessment_attempts | n = Σ attempts | ei_gold.performance_cells | - |
| `assessments.count` | 1 | Assessments | measured | assessments | count distinct assessment_id | ei_gold.assessment_cells | - |
| `subjects.covered` | 1 | Subjects covered | measured | subjects | count distinct subject_id | ei_gold.performance_cells | - |
| `topics.analyzed` | 1 | Topics analyzed | measured | topics | count distinct topic_id | ei_gold.topic_cells | - |
| `score.mean` | 1 | Average performance | measured | not_a_count | S / n | ei_gold.performance_cells | n >= 1 |
| `score.stddev` | 1 | Score standard deviation | measured | not_a_count | sqrt((Q - S²/n) / (n - 1)) | ei_gold.performance_cells | n >= 2 |
| `score.ci95` | 1 | 95 % confidence interval of the mean | estimate | not_a_count | mean ± 1.96 · sd / sqrt(n), clipped to 0-100 | ei_gold.performance_cells | n >= 2 |
| `score.median_approx` | 1 | Median performance (approx.) | estimate | not_a_count | linear interpolation in the bucket holding the 50th percentile | ei_gold.performance_cells | - |
| `completion.rate` | 1 | Assessment completion rate | measured | not_a_count | 1 - Σ unanswered / Σ questions presented | ei_gold.performance_cells | - |
| `data.quality_score` | 1 | Data quality score | measured | import_records | 100 · Σ accepted_rows / Σ total_rows | postgres.import_jobs | - |
| `trend.last_change` | 1 | Latest period change | measured | not_a_count | (mean_last - mean_prev) / mean_prev | ei_gold.performance_cells | at least 3 periods with data |
| `subject.improvement` | 1 | Subject improvement | measured | not_a_count | (mean_last - mean_prev) / mean_prev | ei_gold.performance_cells | 2 months with data |
| `topic.correct_rate` | 1 | Topic correct rate | measured | individual_answers | Σ correct / Σ responses | ei_gold.topic_cells | - |
| `topic.strength` | 1 | Topic strength class | measured | not_a_count | rate >= mean + 0.05: strong; rate <= mean - 0.05: weak | ei_gold.topic_cells | - |
| `question.correct_rate` | 2 | Question correct rate | measured | individual_answers | Σ correct / Σ responses | ei_gold.question_cells | - |
| `question.discrimination` | 2 | Discrimination index | estimate | not_a_count | uncorrected point-biserial, months with >= 50 responses, response-weighted | ei_gold.question_cells | >= 50 responses per month |
| `question.flags` | 2 | Question quality flags | measured | not_a_count | thresholds on correct rate and discrimination | ei_gold.question_cells | - |
| `question.irt_difficulty` | 2 | Rasch item difficulty | prediction | not_a_count | MML-EM Rasch estimate | postgres.item_calibrations | - |
| `question.calibration_status` | 2 | Calibration status | prediction | not_a_count | infit, outfit within FIT_RANGE | postgres.item_calibrations | - |
| `question.response_time_median` | 1 | Median response time (approx.) | estimate | not_a_count | interpolated in a 10-bucket log-scale histogram of measured response times | ei_gold.question_cells_v2 | >= 30 timed responses |
| `assessment.difficulty_index` | 1 | Assessment difficulty index | measured | not_a_count | mean / 100 | ei_gold.assessment_cells | - |

## `attempts.total` — Assessment attempts (v1)

Number of completed assessment attempts in non-suppressed cells.

- Formula: n = Σ attempts (attempts)
- Kind: measured; counts: assessment_attempts
- Sources: ei_gold.performance_cells; computed by view `overview` field `attempts`
- Aggregation: sum
- Dimensions: subject, grade, assessment_type, month
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, grade, assessment_type
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views

## `assessments.count` — Assessments (v1)

Distinct assessments (tests) with at least one non-suppressed cell.

- Formula: count distinct assessment_id (assessments)
- Kind: measured; counts: assessments
- Sources: ei_gold.assessment_cells; computed by view `overview` field `assessments`
- Aggregation: count distinct
- Dimensions: -
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, assessment_type
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views

## `subjects.covered` — Subjects covered (v1)

Distinct subjects with non-suppressed performance cells.

- Formula: count distinct subject_id (subjects)
- Kind: measured; counts: subjects
- Sources: ei_gold.performance_cells; computed by view `overview` field `subjects_covered`
- Aggregation: count distinct
- Dimensions: -
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, grade, assessment_type
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views

## `topics.analyzed` — Topics analyzed (v1)

Distinct non-null topics with non-suppressed topic cells.

- Formula: count distinct topic_id (topics)
- Kind: measured; counts: topics
- Sources: ei_gold.topic_cells; computed by view `overview` field `topics_analyzed`
- Aggregation: count distinct
- Dimensions: -
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, grade, assessment_type
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views

## `score.mean` — Average performance (v1)

Mean normalized score (0-100) of assessment attempts.

- Formula: S / n (points (0-100))
- Kind: measured; counts: not_a_count
- Sources: ei_gold.performance_cells; computed by view `overview` field `average_score`
- Aggregation: ratio of sums
- Dimensions: subject, grade, assessment_type, month
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, grade, assessment_type
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: n >= 1
- Validation: test_semantic::test_bindings_match_views

## `score.stddev` — Score standard deviation (v1)

Sample standard deviation of normalized scores.

- Formula: sqrt((Q - S²/n) / (n - 1)) (points)
- Kind: measured; counts: not_a_count
- Sources: ei_gold.performance_cells; computed by view `overview` field `stddev`
- Aggregation: from additive moments
- Dimensions: subject, grade, assessment_type, month
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, grade, assessment_type
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: n >= 2
- Validation: test_semantic::test_bindings_match_views

## `score.ci95` — 95 % confidence interval of the mean (v1)

Normal-approximation interval for the mean score; quantifies sampling uncertainty.

- Formula: mean ± 1.96 · sd / sqrt(n), clipped to 0-100 (points)
- Kind: estimate; counts: not_a_count
- Sources: ei_gold.performance_cells; computed by view `overview` field `ci95`
- Aggregation: from additive moments
- Dimensions: subject, grade, assessment_type, month
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, grade, assessment_type
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: n >= 2
- Validation: test_semantic::test_bindings_match_views

## `score.median_approx` — Median performance (approx.) (v1)

Median interpolated inside 10-point histogram buckets; error at most 5 points.

- Formula: linear interpolation in the bucket holding the 50th percentile (points)
- Kind: estimate; counts: not_a_count
- Sources: ei_gold.performance_cells; computed by view `overview` field `median_score_approx`
- Aggregation: histogram sum
- Dimensions: subject, grade, assessment_type, month
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, grade, assessment_type
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views

## `completion.rate` — Assessment completion rate (v1)

Share of presented questions that were answered.

- Formula: 1 - Σ unanswered / Σ questions presented (share (0-1))
- Kind: measured; counts: not_a_count
- Sources: ei_gold.performance_cells; computed by view `overview` field `completion_rate`
- Aggregation: ratio of sums
- Dimensions: subject, grade, assessment_type, month
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, grade, assessment_type
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views

## `data.quality_score` — Data quality score (v1)

Share of submitted records accepted by validation in successful imports.

- Formula: 100 · Σ accepted_rows / Σ total_rows (percent)
- Kind: measured; counts: import_records
- Sources: postgres.import_jobs; computed by view `overview` field `data_quality_score`
- Aggregation: ratio of sums
- Dimensions: -
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic
- Excluded: failed and running import jobs
- Privacy: operational
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views

## `trend.last_change` — Latest period change (v1)

Relative change of mean score between the last two periods.

- Formula: (mean_last - mean_prev) / mean_prev (share)
- Kind: measured; counts: not_a_count
- Sources: ei_gold.performance_cells; computed by view `trends` field `last_change`
- Aggregation: ratio of sums per period
- Dimensions: month, quarter, year
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, grade, assessment_type
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: at least 3 periods with data
- Validation: test_semantic::test_bindings_match_views

## `subject.improvement` — Subject improvement (v1)

Relative change of a subject's mean score over its last two months with data.

- Formula: (mean_last - mean_prev) / mean_prev (share)
- Kind: measured; counts: not_a_count
- Sources: ei_gold.performance_cells; computed by view `subjects` field `improvement_last_period`
- Aggregation: ratio of sums per month
- Dimensions: subject
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, grade, assessment_type
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: 2 months with data
- Validation: test_semantic::test_bindings_match_views

## `topic.correct_rate` — Topic correct rate (v1)

Share of answers to a topic's questions that were correct.

- Formula: Σ correct / Σ responses (share (0-1))
- Kind: measured; counts: individual_answers
- Sources: ei_gold.topic_cells; computed by view `topics` field `correct_rate`
- Aggregation: ratio of sums
- Dimensions: subject, topic, grade, assessment_type, month
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, grade, assessment_type, topic
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views

## `topic.strength` — Topic strength class (v1)

strong / weak / typical relative to the mean of topic correct rates (±0.05).

- Formula: rate >= mean + 0.05: strong; rate <= mean - 0.05: weak (class)
- Kind: measured; counts: not_a_count
- Sources: ei_gold.topic_cells; computed by view `topics` field `strength`
- Aggregation: classification
- Dimensions: topic
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, grade, assessment_type, topic
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views

## `question.correct_rate` — Question correct rate (v2)

Share of answers to a question that were correct (classical p-value).

- Formula: Σ correct / Σ responses (share (0-1))
- Kind: measured; counts: individual_answers
- Sources: ei_gold.question_cells; computed by view `questions` field `correct_rate`
- Aggregation: ratio of sums
- Dimensions: question, content_version, month
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, topic
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views

## `question.discrimination` — Discrimination index (v2)

Item-total point-biserial correlation; low values mean the item does not separate stronger from weaker learners.

- Formula: uncorrected point-biserial, months with >= 50 responses, response-weighted (correlation (-1..1))
- Kind: estimate; counts: not_a_count
- Sources: ei_gold.question_cells; computed by view `questions` field `discrimination_index`
- Aggregation: response-weighted mean
- Dimensions: question, content_version
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, topic
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: >= 50 responses per month
- Validation: test_semantic::test_bindings_match_views

## `question.flags` — Question quality flags (v2)

too_easy (> 0.95 correct), too_hard (< 0.20), low_discrimination (< 0.20).

- Formula: thresholds on correct rate and discrimination (flags)
- Kind: measured; counts: not_a_count
- Sources: ei_gold.question_cells; computed by view `questions` field `flags`
- Aggregation: rule
- Dimensions: question, content_version
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, topic
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views

## `question.irt_difficulty` — Rasch item difficulty (v2)

Item difficulty from the deployed, approved Rasch calibration (logits).

- Formula: MML-EM Rasch estimate (logits)
- Kind: prediction; counts: not_a_count
- Sources: postgres.item_calibrations; computed by view `questions` field `irt_difficulty`
- Aggregation: model estimate
- Dimensions: question, content_version
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic
- Excluded: items of undeployed or rejected models
- Privacy: aggregate_k_suppressed
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views

## `question.calibration_status` — Calibration status (v2)

calibrated when infit and outfit lie in the accepted range, otherwise misfit.

- Formula: infit, outfit within FIT_RANGE (class)
- Kind: prediction; counts: not_a_count
- Sources: postgres.item_calibrations; computed by view `questions` field `calibration_status`
- Aggregation: rule on model fit
- Dimensions: question, content_version
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views

## `question.response_time_median` — Median response time (approx.) (v1)

Median time spent on a question, over answers whose time was actually measured; NULL (not 0) when unknown, and not reported below 30 timed answers.

- Formula: interpolated in a 10-bucket log-scale histogram of measured response times (milliseconds)
- Kind: estimate; counts: not_a_count
- Sources: ei_gold.question_cells_v2; computed by view `questions` field `response_time_ms_approx`
- Aggregation: histogram sum
- Dimensions: question, content_version
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, topic
- Excluded: answers without a measured time, suppressed gold cells (< k learners)
- Privacy: aggregate_k_suppressed
- Minimum sample: >= 30 timed responses
- Validation: test_semantic::test_bindings_match_views

## `assessment.difficulty_index` — Assessment difficulty index (v1)

Classical p-value of an assessment (higher = easier).

- Formula: mean / 100 (share (0-1))
- Kind: measured; counts: not_a_count
- Sources: ei_gold.assessment_cells; computed by view `assessments` field `difficulty_index`
- Aggregation: ratio of sums
- Dimensions: assessment
- Time window: selected months of the published gold version
- Population: learners of one organization in the published gold version
- Filters: organization, synthetic, date_range, subject, assessment_type
- Excluded: suppressed gold cells (< k learners), unapproved dataset versions
- Privacy: aggregate_k_suppressed
- Minimum sample: -
- Validation: test_semantic::test_bindings_match_views
