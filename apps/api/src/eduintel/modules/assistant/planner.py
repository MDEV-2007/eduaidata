"""Approved query plans. The assistant never generates SQL: every intent maps to a fixed
set of deterministic analytics operations and governed metrics, validated here."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from eduintel.modules.assistant.intents import Intent
from eduintel.modules.semantic import registry

Operation = Literal[
    "overview",
    "trends",
    "subjects",
    "topics",
    "questions_hardest",
    "questions_discrimination",
]
ALLOWED_OPERATIONS: frozenset[str] = frozenset(Operation.__args__)  # type: ignore[attr-defined]


@dataclass(frozen=True, slots=True)
class Template:
    operations: tuple[Operation, ...]
    metrics: tuple[str, ...]
    description: str
    examples: tuple[str, ...]


TEMPLATES: dict[Intent, Template] = {
    Intent.TOPIC_STRUGGLE: Template(
        ("topics", "questions_hardest"),
        ("topic.correct_rate", "topic.strength", "question.correct_rate", "question.flags"),
        "Weak topics, how far below the topic average they are, their trend and the "
        "questions that drive most mistakes.",
        ("Why are students struggling with Algebra?", "Qaysi mavzularda o'quvchilar zaif?"),
    ),
    Intent.PERSISTENT_GAPS: Template(
        ("topics",),
        ("topic.correct_rate",),
        "Topics below the average topic correct rate in every month with data.",
        ("Which knowledge gaps persist over time?",),
    ),
    Intent.ITEM_REVIEW: Template(
        ("questions_hardest",),
        (
            "question.flags",
            "question.discrimination",
            "question.calibration_status",
            "question.correct_rate",
        ),
        "Items with statistical warning signs (quality flags, Rasch misfit, low "
        "discrimination) that a subject expert should review.",
        ("Which assessment items require review?", "Which questions may have ambiguous wording?"),
    ),
    Intent.LOW_DISCRIMINATION: Template(
        ("questions_discrimination",),
        ("question.discrimination", "question.correct_rate"),
        "Questions whose discrimination index is below 0.20.",
        ("Which questions have poor discrimination?",),
    ),
    Intent.TREND: Template(
        ("trends",),
        ("score.mean", "score.ci95", "attempts.total", "trend.last_change"),
        "Mean score per period with confidence intervals.",
        ("How does student performance change across assessments?",),
    ),
    Intent.SUBJECT_IMPROVEMENT: Template(
        ("subjects",),
        ("subject.improvement", "score.mean", "attempts.total"),
        "Subjects ranked by change of mean score over their last two months.",
        ("Which subjects show the greatest improvement?",),
    ),
    Intent.RELIABILITY: Template(
        ("overview", "questions_hardest"),
        ("attempts.total", "score.ci95", "question.calibration_status", "data.quality_score"),
        "Sample size, confidence interval width, suppression share, data quality and "
        "calibration coverage.",
        ("How reliable are observed test results?",),
    ),
    Intent.STATISTICAL_SUPPORT: Template(
        ("subjects", "trends"),
        ("score.mean", "score.ci95", "attempts.total"),
        "Which subject differences have non-overlapping 95 % intervals and whether the "
        "history is long enough for a trend.",
        ("Which conclusions are statistically supported by available data?",),
    ),
    Intent.OVERVIEW: Template(
        ("overview",),
        (
            "attempts.total",
            "assessments.count",
            "score.mean",
            "score.ci95",
            "completion.rate",
            "topics.analyzed",
        ),
        "Headline figures of the published dataset version.",
        ("Give me an overview.",),
    ),
    Intent.LEARNING_PATTERNS: Template(
        (),
        (),
        "Not answerable: needs learner-level behaviour data, which aggregated gold does "
        "not contain.",
        ("Which learning patterns correlate with improved outcomes?",),
    ),
    Intent.UNKNOWN: Template((), (), "Question type not supported.", ()),
}


class InvalidPlanError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Plan:
    intent: Intent
    operations: tuple[Operation, ...]
    metrics: tuple[str, ...]
    granularity: str = "month"
    filters: dict[str, str] = field(default_factory=dict)


def build(intent: Intent, *, granularity: str = "month", filters: dict[str, str]) -> Plan:
    template = TEMPLATES[intent]
    plan = Plan(intent, template.operations, template.metrics, granularity, dict(filters))
    validate(plan)
    return plan


def validate(plan: Plan) -> None:
    unknown_ops = [op for op in plan.operations if op not in ALLOWED_OPERATIONS]
    if unknown_ops:
        raise InvalidPlanError(f"operations not approved: {unknown_ops}")
    unknown_metrics = [m for m in plan.metrics if not registry.exists(m)]
    if unknown_metrics:
        raise InvalidPlanError(f"metrics not in the semantic registry: {unknown_metrics}")
    if plan.granularity not in ("month", "quarter", "year"):
        raise InvalidPlanError("granularity not approved")
    allowed_filters = {"subject_id", "topic_id", "grade"}
    if set(plan.filters) - allowed_filters:
        raise InvalidPlanError("filter not approved")
