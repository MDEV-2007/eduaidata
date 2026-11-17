# EduResearch

Status: Phase 6 implemented on synthetic data. Code: `apps/api/src/eduintel/modules/research/`.

## What researchers get

- **Dataset catalog** — the approved versions of the `assessment_analytics` gold dataset
  of an organization (real and synthetic separately), with a column dictionary and lineage.
- **Projects** — a title and a research question, per organization and data kind.
- **Analyses** — saved statistical analyses, each pinned to one approved gold version (or
  one model version) and stored with its specification, result, result SHA-256 and code
  version. **Re-run** recomputes on the pinned version and records whether the hash
  matched (`reproduced`).
- **Reports** — `GET /api/v1/research/projects/{id}/report.md`: question, every analysis
  with its specification, data version and lineage, code version, hash, reproduction
  status and results; plus export history.
- **Exports** — CSV or Parquet of one gold cell table of one approved version.

## Statistical tools

All tests run on gold sufficient statistics (n, Σx, Σx², counts per cell), never on rows.
Suppressed cells are excluded and the number excluded is reported with every result.

| Analysis | Method | Output |
|----------|--------|--------|
| `group_comparison` | Welch two-sample t-test on normalized scores | means, difference with 95 % CI, t, df, p, Cohen's d |
| `anova` | one-way ANOVA | F, df, p, η², group means |
| `proportion_comparison` | two-proportion z-test on correct answers | proportions, difference with 95 % CI, z, p |
| `trend_test` | weighted least squares of monthly means on time (weights = attempts) | slope per month with 95 % CI, p (needs 3+ months) |
| `distribution` | 10-point score histogram | mean, SD, approximate median, buckets |
| `model_evaluation` | snapshot of a registered model version | metrics, evaluation, lineage |

Group dimensions: grade, assessment type, subject, month (and topic for proportions).
Numeric results are rounded to 8 significant digits so floating-point summation order
cannot change the hash. The formulas match scipy on raw data (`tests/test_research.py`).

Interpretation caveat: attempts by the same learner are not independent; p-values treat
attempts as independent observations and are therefore optimistic. Use effect sizes and
confidence intervals, not p-values alone.

## Governance

- Reading projects and the catalog: `gold:read` in the organization. Creating projects,
  analyses and export requests: `dataset:export:request`.
- Export approval: `dataset:export:approve`, by someone other than the requester. Approved
  exports expire after 7 days, can be downloaded only by the requester, and every
  download is audited. Exports never contain learner pseudonyms, suppressed cells or the
  organization ID column; synthetic CSVs start with a `# SYNTHETIC DATA` line.
- Reproducibility is protected by retention: gold builds referenced by an analysis or a
  non-rejected export are never deleted by later imports.
