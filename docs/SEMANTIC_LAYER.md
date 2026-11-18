# Semantic Analytics Layer

Code: `apps/api/src/eduintel/modules/semantic/registry.py`. API:
`GET /api/v1/semantic/metrics`, `GET /api/v1/semantic/metrics/{id}`.

The registry holds one governed definition per metric. Dashboards, the Education
Analytics Assistant and EduAPI read the same deterministic analytics functions
(`modules/analytics`), and each definition is **bound** to the view and field that
computes it. `tests/test_semantic.py::test_bindings_match_views` fails if a binding stops
matching the live response, so a definition cannot silently drift from its calculation.

## Fields (extratask.md §5)

| Field | Meaning |
|-------|---------|
| `id`, `name`, `version` | stable identifier, display name, definition version (bump on any change of meaning) |
| `definition`, `formula`, `unit` | what it measures and exactly how |
| `kind` | `measured` fact, statistical `estimate`, or model `prediction` (§4.3) |
| `counts` | unit of a count: assessment attempts, individual answers, assessments, questions, topics, subjects, import records — never interchangeable (§5.1) |
| `sources` | gold tables or PostgreSQL tables used |
| `view`, `field` | binding to the analytics view and response field |
| `time_window`, `population`, `filters`, `dimensions` | scope |
| `aggregation` | how cells combine (sum, ratio of sums, additive moments, …) |
| `excluded` | records left out (suppressed cells, unapproved versions, …) |
| `privacy` | `aggregate_k_suppressed` or `operational` |
| `min_sample` | minimum data for the statistic to be reported |
| `validation` | tests that validate the metric |

## Metrics (v1)

Full generated list: [METRIC_REGISTRY.md](METRIC_REGISTRY.md).

attempts.total, assessments.count, subjects.covered, topics.analyzed, score.mean,
score.stddev, score.ci95, score.median_approx, completion.rate, data.quality_score,
trend.last_change, subject.improvement, topic.correct_rate, topic.strength,
question.correct_rate, question.discrimination, question.flags, question.irt_difficulty,
question.calibration_status, assessment.difficulty_index. Formulas: docs/ANALYTICS_METRICS.md.

## Changing a metric

1. Change the calculation in `modules/analytics` and its definition together.
2. Bump `version`; describe the change in the commit.
3. Keep or extend the validation test.

## Validation against IlmIldizi (§5.1)

Once the IlmIldizi integration exists, metrics that IlmIldizi also shows (attempts,
average score, correct / incorrect / skipped answers) will be recalculated from the
underlying records and compared with IlmIldizi's figures; discrepancies are investigated,
not accepted. Not possible yet: no IlmIldizi data is ingested (Phase 5 is blocked).
