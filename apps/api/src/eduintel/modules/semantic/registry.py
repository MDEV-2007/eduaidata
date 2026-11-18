"""Semantic metric registry (docs/SEMANTIC_LAYER.md).

One governed definition per metric. Dashboards, the Education Analytics Assistant and
EduAPI read metrics through these definitions, so every product reports the same number
for the same question. Each definition is bound to the deterministic analytics view and
field that computes it (``modules/analytics``); the binding is checked by
``tests/test_semantic.py``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from dataclasses import field as dataclass_field
from enum import StrEnum
from typing import Any, Literal

View = Literal["overview", "trends", "subjects", "topics", "questions", "assessments"]


class Kind(StrEnum):
    """Spec §4.3: measured facts, statistical estimates and model predictions differ."""

    MEASURED = "measured"
    ESTIMATE = "estimate"
    PREDICTION = "prediction"


class Counts(StrEnum):
    """The unit a count refers to. Spec §5.1: these are never interchangeable."""

    ATTEMPTS = "assessment_attempts"
    ANSWERS = "individual_answers"
    ASSESSMENTS = "assessments"
    QUESTIONS = "questions"
    TOPICS = "topics"
    SUBJECTS = "subjects"
    IMPORT_RECORDS = "import_records"
    NONE = "not_a_count"


class Privacy(StrEnum):
    K_SUPPRESSED = "aggregate_k_suppressed"  # gold cells below k excluded
    OPERATIONAL = "operational"  # pipeline metadata, no learner data


_GOLD_FILTERS = ("organization", "synthetic", "date_range", "subject", "grade", "assessment_type")
_EXCLUDED = ("suppressed gold cells (< k learners)", "unapproved dataset versions")


@dataclass(frozen=True, slots=True)
class Metric:
    id: str
    name: str
    definition: str
    formula: str
    unit: str
    kind: Kind
    counts: Counts
    sources: tuple[str, ...]
    view: View
    field: str
    aggregation: str
    dimensions: tuple[str, ...]
    time_window: str = "selected months of the published gold version"
    population: str = "learners of one organization in the published gold version"
    filters: tuple[str, ...] = _GOLD_FILTERS
    excluded: tuple[str, ...] = _EXCLUDED
    privacy: Privacy = Privacy.K_SUPPRESSED
    min_sample: str | None = None
    version: int = 1
    validation: tuple[str, ...] = dataclass_field(
        default=("test_semantic::test_bindings_match_views",)
    )

    def describe(self) -> dict[str, Any]:
        return {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(self).items()}


_M = Metric
METRICS: tuple[Metric, ...] = (
    _M(
        "attempts.total",
        "Assessment attempts",
        "Number of completed assessment attempts in non-suppressed cells.",
        "n = Σ attempts",
        "attempts",
        Kind.MEASURED,
        Counts.ATTEMPTS,
        ("ei_gold.performance_cells",),
        "overview",
        "attempts",
        "sum",
        ("subject", "grade", "assessment_type", "month"),
    ),
    _M(
        "assessments.count",
        "Assessments",
        "Distinct assessments (tests) with at least one non-suppressed cell.",
        "count distinct assessment_id",
        "assessments",
        Kind.MEASURED,
        Counts.ASSESSMENTS,
        ("ei_gold.assessment_cells",),
        "overview",
        "assessments",
        "count distinct",
        (),
        filters=("organization", "synthetic", "date_range", "subject", "assessment_type"),
    ),
    _M(
        "subjects.covered",
        "Subjects covered",
        "Distinct subjects with non-suppressed performance cells.",
        "count distinct subject_id",
        "subjects",
        Kind.MEASURED,
        Counts.SUBJECTS,
        ("ei_gold.performance_cells",),
        "overview",
        "subjects_covered",
        "count distinct",
        (),
    ),
    _M(
        "topics.analyzed",
        "Topics analyzed",
        "Distinct non-null topics with non-suppressed topic cells.",
        "count distinct topic_id",
        "topics",
        Kind.MEASURED,
        Counts.TOPICS,
        ("ei_gold.topic_cells",),
        "overview",
        "topics_analyzed",
        "count distinct",
        (),
    ),
    _M(
        "score.mean",
        "Average performance",
        "Mean normalized score (0-100) of assessment attempts.",
        "S / n",
        "points (0-100)",
        Kind.MEASURED,
        Counts.NONE,
        ("ei_gold.performance_cells",),
        "overview",
        "average_score",
        "ratio of sums",
        ("subject", "grade", "assessment_type", "month"),
        min_sample="n >= 1",
    ),
    _M(
        "score.stddev",
        "Score standard deviation",
        "Sample standard deviation of normalized scores.",
        "sqrt((Q - S²/n) / (n - 1))",
        "points",
        Kind.MEASURED,
        Counts.NONE,
        ("ei_gold.performance_cells",),
        "overview",
        "stddev",
        "from additive moments",
        ("subject", "grade", "assessment_type", "month"),
        min_sample="n >= 2",
    ),
    _M(
        "score.ci95",
        "95 % confidence interval of the mean",
        "Normal-approximation interval for the mean score; quantifies sampling uncertainty.",
        "mean ± 1.96 · sd / sqrt(n), clipped to 0-100",
        "points",
        Kind.ESTIMATE,
        Counts.NONE,
        ("ei_gold.performance_cells",),
        "overview",
        "ci95",
        "from additive moments",
        ("subject", "grade", "assessment_type", "month"),
        min_sample="n >= 2",
    ),
    _M(
        "score.median_approx",
        "Median performance (approx.)",
        "Median interpolated inside 10-point histogram buckets; error at most 5 points.",
        "linear interpolation in the bucket holding the 50th percentile",
        "points",
        Kind.ESTIMATE,
        Counts.NONE,
        ("ei_gold.performance_cells",),
        "overview",
        "median_score_approx",
        "histogram sum",
        ("subject", "grade", "assessment_type", "month"),
    ),
    _M(
        "completion.rate",
        "Assessment completion rate",
        "Share of presented questions that were answered.",
        "1 - Σ unanswered / Σ questions presented",
        "share (0-1)",
        Kind.MEASURED,
        Counts.NONE,
        ("ei_gold.performance_cells",),
        "overview",
        "completion_rate",
        "ratio of sums",
        ("subject", "grade", "assessment_type", "month"),
    ),
    _M(
        "data.quality_score",
        "Data quality score",
        "Share of submitted records accepted by validation in successful imports.",
        "100 · Σ accepted_rows / Σ total_rows",
        "percent",
        Kind.MEASURED,
        Counts.IMPORT_RECORDS,
        ("postgres.import_jobs",),
        "overview",
        "data_quality_score",
        "ratio of sums",
        (),
        filters=("organization", "synthetic"),
        excluded=("failed and running import jobs",),
        privacy=Privacy.OPERATIONAL,
    ),
    _M(
        "trend.last_change",
        "Latest period change",
        "Relative change of mean score between the last two periods.",
        "(mean_last - mean_prev) / mean_prev",
        "share",
        Kind.MEASURED,
        Counts.NONE,
        ("ei_gold.performance_cells",),
        "trends",
        "last_change",
        "ratio of sums per period",
        ("month", "quarter", "year"),
        min_sample="at least 3 periods with data",
    ),
    _M(
        "subject.improvement",
        "Subject improvement",
        "Relative change of a subject's mean score over its last two months with data.",
        "(mean_last - mean_prev) / mean_prev",
        "share",
        Kind.MEASURED,
        Counts.NONE,
        ("ei_gold.performance_cells",),
        "subjects",
        "improvement_last_period",
        "ratio of sums per month",
        ("subject",),
        min_sample="2 months with data",
    ),
    _M(
        "topic.correct_rate",
        "Topic correct rate",
        "Share of answers to a topic's questions that were correct.",
        "Σ correct / Σ responses",
        "share (0-1)",
        Kind.MEASURED,
        Counts.ANSWERS,
        ("ei_gold.topic_cells",),
        "topics",
        "correct_rate",
        "ratio of sums",
        ("subject", "topic", "grade", "assessment_type", "month"),
        filters=(*_GOLD_FILTERS, "topic"),
    ),
    _M(
        "topic.strength",
        "Topic strength class",
        "strong / weak / typical relative to the mean of topic correct rates (±0.05).",
        "rate >= mean + 0.05: strong; rate <= mean - 0.05: weak",
        "class",
        Kind.MEASURED,
        Counts.NONE,
        ("ei_gold.topic_cells",),
        "topics",
        "strength",
        "classification",
        ("topic",),
        filters=(*_GOLD_FILTERS, "topic"),
    ),
    _M(
        "question.correct_rate",
        "Question correct rate",
        "Share of answers to a question that were correct (classical p-value).",
        "Σ correct / Σ responses",
        "share (0-1)",
        Kind.MEASURED,
        Counts.ANSWERS,
        ("ei_gold.question_cells",),
        "questions",
        "correct_rate",
        "ratio of sums",
        ("question", "content_version", "month"),
        filters=("organization", "synthetic", "date_range", "subject", "topic"),
        version=2,
    ),
    _M(
        "question.discrimination",
        "Discrimination index",
        "Item-total point-biserial correlation; low values mean the item does not separate "
        "stronger from weaker learners.",
        "uncorrected point-biserial, months with >= 50 responses, response-weighted",
        "correlation (-1..1)",
        Kind.ESTIMATE,
        Counts.NONE,
        ("ei_gold.question_cells",),
        "questions",
        "discrimination_index",
        "response-weighted mean",
        ("question", "content_version"),
        filters=("organization", "synthetic", "date_range", "subject", "topic"),
        min_sample=">= 50 responses per month",
        version=2,
    ),
    _M(
        "question.flags",
        "Question quality flags",
        "too_easy (> 0.95 correct), too_hard (< 0.20), low_discrimination (< 0.20).",
        "thresholds on correct rate and discrimination",
        "flags",
        Kind.MEASURED,
        Counts.NONE,
        ("ei_gold.question_cells",),
        "questions",
        "flags",
        "rule",
        ("question", "content_version"),
        filters=("organization", "synthetic", "date_range", "subject", "topic"),
        version=2,
    ),
    _M(
        "question.irt_difficulty",
        "Rasch item difficulty",
        "Item difficulty from the deployed, approved Rasch calibration (logits).",
        "MML-EM Rasch estimate",
        "logits",
        Kind.PREDICTION,
        Counts.NONE,
        ("postgres.item_calibrations",),
        "questions",
        "irt_difficulty",
        "model estimate",
        ("question", "content_version"),
        filters=("organization", "synthetic"),
        excluded=("items of undeployed or rejected models",),
        version=2,
    ),
    _M(
        "question.calibration_status",
        "Calibration status",
        "calibrated when infit and outfit lie in the accepted range, otherwise misfit.",
        "infit, outfit within FIT_RANGE",
        "class",
        Kind.PREDICTION,
        Counts.NONE,
        ("postgres.item_calibrations",),
        "questions",
        "calibration_status",
        "rule on model fit",
        ("question", "content_version"),
        filters=("organization", "synthetic"),
        version=2,
    ),
    _M(
        "question.response_time_median",
        "Median response time (approx.)",
        "Median time spent on a question, over answers whose time was actually measured; "
        "NULL (not 0) when unknown, and not reported below 30 timed answers.",
        "interpolated in a 10-bucket log-scale histogram of measured response times",
        "milliseconds",
        Kind.ESTIMATE,
        Counts.NONE,
        ("ei_gold.question_cells_v2",),
        "questions",
        "response_time_ms_approx",
        "histogram sum",
        ("question", "content_version"),
        filters=("organization", "synthetic", "date_range", "subject", "topic"),
        min_sample=">= 30 timed responses",
        excluded=("answers without a measured time", "suppressed gold cells (< k learners)"),
    ),
    _M(
        "assessment.difficulty_index",
        "Assessment difficulty index",
        "Classical p-value of an assessment (higher = easier).",
        "mean / 100",
        "share (0-1)",
        Kind.MEASURED,
        Counts.NONE,
        ("ei_gold.assessment_cells",),
        "assessments",
        "difficulty_index",
        "ratio of sums",
        ("assessment",),
        filters=("organization", "synthetic", "date_range", "subject", "assessment_type"),
    ),
)

_BY_ID = {m.id: m for m in METRICS}


class UnknownMetricError(KeyError):
    pass


def get(metric_id: str) -> Metric:
    try:
        return _BY_ID[metric_id]
    except KeyError as exc:
        raise UnknownMetricError(metric_id) from exc


def exists(metric_id: str) -> bool:
    return metric_id in _BY_ID


def markdown() -> str:
    """docs/METRIC_REGISTRY.md is generated from this registry (``eduintel metrics-doc``);
    a test fails when the committed file drifts from the code."""
    lines = [
        "# Metric Registry",
        "",
        "Generated from `apps/api/src/eduintel/modules/semantic/registry.py` by",
        "`eduintel metrics-doc`. Do not edit by hand.",
        "Concepts: [SEMANTIC_LAYER.md](SEMANTIC_LAYER.md).",
        "",
        "| ID | v | Name | Kind | Counts | Formula | Source | Min sample |",
        "|----|---|------|------|--------|---------|--------|------------|",
    ]
    for m in METRICS:
        lines.append(
            f"| `{m.id}` | {m.version} | {m.name} | {m.kind.value} | {m.counts.value} | "
            f"{m.formula} | {', '.join(m.sources)} | {m.min_sample or '-'} |"
        )
    for m in METRICS:
        lines += [
            "",
            f"## `{m.id}` — {m.name} (v{m.version})",
            "",
            m.definition,
            "",
            f"- Formula: {m.formula} ({m.unit})",
            f"- Kind: {m.kind.value}; counts: {m.counts.value}",
            f"- Sources: {', '.join(m.sources)}; computed by view `{m.view}` field `{m.field}`",
            f"- Aggregation: {m.aggregation}",
            f"- Dimensions: {', '.join(m.dimensions) or '-'}",
            f"- Time window: {m.time_window}",
            f"- Population: {m.population}",
            f"- Filters: {', '.join(m.filters)}",
            f"- Excluded: {', '.join(m.excluded)}",
            f"- Privacy: {m.privacy.value}",
            f"- Minimum sample: {m.min_sample or '-'}",
            f"- Validation: {', '.join(m.validation)}",
        ]
    return "\n".join(lines) + "\n"
