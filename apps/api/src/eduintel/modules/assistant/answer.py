"""Execute an approved plan on the deterministic analytics engine and compose the answer.

Every number in an answer comes from an analytics view bound to a governed metric. Text
is produced from templates, so the assistant is fully useful without an LLM; an optional
explainer may rephrase it but is checked by ``explain.invented_numbers``.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from itertools import combinations
from statistics import fmean
from typing import Any

from eduintel.modules.analytics.service import Analytics
from eduintel.modules.assistant.intents import Intent
from eduintel.modules.assistant.planner import TEMPLATES, Operation, Plan
from eduintel.modules.semantic import registry

GAP_MARGIN = 0.05  # same margin as topic strength classification
LOW_DISCRIMINATION = 0.2
MAX_ROWS = 15


@dataclass(slots=True)
class Fact:
    metric: str
    label: str
    value: Any
    kind: str = ""
    n: int | None = None
    unit: str = ""

    def __post_init__(self) -> None:
        metric = registry.get(self.metric)
        self.kind = self.kind or metric.kind.value
        self.unit = self.unit or metric.unit


@dataclass(slots=True)
class Answer:
    intent: str
    answered: bool
    summary: str
    facts: list[Fact] = field(default_factory=list)
    table: dict[str, Any] | None = None
    chart: dict[str, Any] | None = None
    caveats: list[str] = field(default_factory=list)
    explanation: str | None = None
    explanation_source: str = "template"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


Results = dict[Operation, dict[str, Any]]


def pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    digits = 2 if 0 < abs(value) < 0.001 else 1
    return f"{value * 100:.{digits}f}%"


def pts(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f}"


def _table(columns: list[str], rows: list[list[Any]]) -> dict[str, Any]:
    return {"columns": columns, "rows": rows[:MAX_ROWS], "total_rows": len(rows)}


async def run(engine: Analytics, plan: Plan) -> Results:
    calls: dict[Operation, Callable[[], Awaitable[dict[str, Any]]]] = {
        "overview": engine.overview,
        "trends": lambda: engine.trends(plan.granularity),  # type: ignore[arg-type]
        "subjects": engine.subjects,
        "topics": engine.topics,
        "questions_hardest": lambda: engine.questions(limit=500, order="hardest"),
        "questions_discrimination": lambda: engine.questions(limit=500, order="discrimination"),
    }
    return {op: await calls[op]() for op in plan.operations}


# --------------------------------------------------------------------------- composers


def _topic_struggle(results: Results, plan: Plan) -> Answer:
    topics = [t for t in results["topics"]["data"] if t["correct_rate"] is not None]
    if not topics:
        return Answer(plan.intent, False, "No topic results in the selected scope.")
    average = fmean(t["correct_rate"] for t in topics)
    focus_id = plan.filters.get("topic_id")
    if focus_id:
        targets = [t for t in topics if t["topic_id"] == focus_id]
        if not targets:
            return Answer(plan.intent, False, "That topic has no results in the selected scope.")
    else:
        targets = [t for t in topics if t["strength"] == "weak"][:3] or topics[:1]
    flagged = defaultdict(list)
    for q in results["questions_hardest"]["data"]:
        if q["flags"]:
            flagged[q["topic"]].append(q)

    facts = [Fact("topic.correct_rate", "Average topic correct rate", round(average, 4))]
    lines = []
    for t in targets:
        gap = average - t["correct_rate"]
        facts.append(Fact("topic.correct_rate", t["topic"], t["correct_rate"], n=t["responses"]))
        line = (
            f"{t['topic']} ({t['subject']}): {pct(t['correct_rate'])} of answers correct, "
            f"{pts(gap * 100)} points below the {pct(average)} topic average"
        )
        progress = [p for p in t["progress"] if p["correct_rate"] is not None]
        if len(progress) >= 2:
            first, last = progress[0], progress[-1]
            direction = "rose" if last["correct_rate"] > first["correct_rate"] else "fell"
            if last["correct_rate"] == first["correct_rate"]:
                direction = "stayed"
            line += (
                f"; it {direction} from {pct(first['correct_rate'])} ({first['period'][:7]}) "
                f"to {pct(last['correct_rate'])} ({last['period'][:7]})"
            )
        mistakes = t["common_mistakes"]
        if mistakes:
            listed = ", ".join(
                f"{m['question']} ({pct(m['incorrect_rate'])} wrong)" for m in mistakes
            )
            line += f". Most missed: {listed}"
        bad_items = flagged.get(t["topic"], [])
        if bad_items:
            verb = "carries" if len(bad_items) == 1 else "carry"
            line += (
                f". {len(bad_items)} of its questions {verb} quality flags, so part of the "
                "difficulty may come from the items rather than from knowledge"
            )
        lines.append(line + ".")
    rows = [
        [t["topic"], t["subject"], t["correct_rate"], t["strength"], t["responses"]] for t in topics
    ]
    return Answer(
        plan.intent,
        True,
        " ".join(lines),
        facts,
        _table(["topic", "subject", "correct_rate", "strength", "responses"], rows),
        {
            "type": "bar",
            "x": [t["topic"] for t in topics[:MAX_ROWS]],
            "series": [
                {"name": "correct_rate", "data": [t["correct_rate"] for t in topics[:MAX_ROWS]]}
            ],
            "reference": round(average, 4),
        },
        [
            "Causes are not measured directly: these are signals from aggregated results "
            "(correct rates, trends, item statistics), not proof of why learners struggle."
        ],
    )


def _persistent_gaps(results: Results, plan: Plan) -> Answer:
    topics = results["topics"]["data"]
    by_period: dict[str, list[float]] = defaultdict(list)
    for t in topics:
        for p in t["progress"]:
            if p["correct_rate"] is not None:
                by_period[p["period"]].append(p["correct_rate"])
    period_mean = {p: fmean(v) for p, v in by_period.items()}
    persistent = []
    for t in topics:
        points = [p for p in t["progress"] if p["correct_rate"] is not None]
        gaps = [period_mean[p["period"]] - p["correct_rate"] for p in points]
        if len(points) >= 2 and all(g >= GAP_MARGIN for g in gaps):
            persistent.append((fmean(gaps), t, points))
    persistent.sort(key=lambda x: x[0], reverse=True)
    if not persistent:
        return Answer(
            plan.intent,
            True,
            f"No topic stayed at least {pts(GAP_MARGIN * 100)} points below the monthly "
            "topic average in every month with data.",
            caveats=["Needs at least 2 months of non-suppressed data per topic."],
        )
    summary = (
        f"{len(persistent)} topic(s) stayed at least {pts(GAP_MARGIN * 100)} points below the "
        "monthly topic average in every month: "
        + "; ".join(
            f"{t['topic']} ({t['subject']}, {len(points)} months, on average "
            f"{pts(gap * 100)} points below)"
            for gap, t, points in persistent[:5]
        )
        + "."
    )
    facts = [
        Fact("topic.correct_rate", t["topic"], t["correct_rate"], n=t["responses"])
        for _, t, _ in persistent
    ]
    periods = sorted(period_mean)
    return Answer(
        plan.intent,
        True,
        summary,
        facts,
        _table(
            ["topic", "subject", "months", "points_below_average"],
            [[t["topic"], t["subject"], len(p), float(pts(g * 100))] for g, t, p in persistent],
        ),
        {
            "type": "line",
            "x": [p[:7] for p in periods],
            "series": [
                {
                    "name": t["topic"],
                    "data": [
                        next((x["correct_rate"] for x in points if x["period"] == p), None)
                        for p in periods
                    ],
                }
                for _, t, points in persistent[:5]
            ]
            + [{"name": "topic average", "data": [round(period_mean[p], 4) for p in periods]}],
        },
    )


def _review_reasons(q: dict[str, Any]) -> list[str]:
    reasons = list(q["flags"])
    disc = q["discrimination_index"]
    if disc is not None and disc < 0 and "low_discrimination" in reasons:
        reasons[reasons.index("low_discrimination")] = "negative_discrimination"
    if q["calibration_status"] == "misfit":
        reasons.append("rasch_misfit")
    if q["unanswered_rate"] is not None and q["unanswered_rate"] > 0.2:
        reasons.append("often_skipped")
    return reasons


def _item_review(results: Results, plan: Plan) -> Answer:
    questions = results["questions_hardest"]["data"]
    flagged = [(q, _review_reasons(q)) for q in questions]
    flagged = [(q, r) for q, r in flagged if r]
    flagged.sort(key=lambda x: (-len(x[1]), x[0]["correct_rate"] or 0))
    if not flagged:
        return Answer(
            plan.intent,
            True,
            f"None of the {len(questions)} questions in scope show a statistical warning sign.",
        )
    counts: dict[str, int] = defaultdict(int)
    for _, reasons in flagged:
        for reason in reasons:
            counts[reason] += 1
    summary = (
        f"{len(flagged)} of {len(questions)} questions should be reviewed. Signals: "
        + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sorted(counts.items()))
        + ". First: "
        + "; ".join(f"{q['question']} ({', '.join(r)})" for q, r in flagged[:3])
        + "."
    )
    return Answer(
        plan.intent,
        True,
        summary,
        [
            Fact("question.flags", q["question"], reasons, n=q["responses"])
            for q, reasons in flagged[:MAX_ROWS]
        ],
        _table(
            ["question", "topic", "correct_rate", "discrimination_index", "calibration", "reasons"],
            [
                [
                    q["question"],
                    q["topic"],
                    q["correct_rate"],
                    q["discrimination_index"],
                    q["calibration_status"],
                    ", ".join(r),
                ]
                for q, r in flagged
            ],
        ),
        None,
        [
            "Wording is not analysed. Low or negative discrimination, Rasch misfit and frequent "
            "skipping are statistical signals often caused by ambiguous wording or a wrong "
            "answer key; an expert has to confirm.",
        ],
    )


def _low_discrimination(results: Results, plan: Plan) -> Answer:
    questions = results["questions_discrimination"]["data"]
    measured = [q for q in questions if q["discrimination_index"] is not None]
    low = [q for q in measured if q["discrimination_index"] < LOW_DISCRIMINATION]
    caveats = []
    if len(measured) < len(questions):
        caveats.append(
            f"{len(questions) - len(measured)} questions have too few responses "
            "(< 50 in a month) for a discrimination index."
        )
    summary = (
        f"{len(low)} of {len(measured)} measured questions have discrimination below "
        f"{LOW_DISCRIMINATION:.2f}"
    )
    if low:
        summary += ". Lowest: " + "; ".join(
            f"{q['question']} ({q['discrimination_index']:.3f})" for q in low[:3]
        )
    return Answer(
        plan.intent,
        True,
        summary + ".",
        [
            Fact(
                "question.discrimination",
                q["question"],
                q["discrimination_index"],
                n=q["responses"],
            )
            for q in low[:MAX_ROWS]
        ],
        _table(
            ["question", "topic", "discrimination_index", "correct_rate", "responses"],
            [
                [
                    q["question"],
                    q["topic"],
                    q["discrimination_index"],
                    q["correct_rate"],
                    q["responses"],
                ]
                for q in low
            ],
        ),
        None,
        caveats,
    )


def _trend(results: Results, plan: Plan) -> Answer:
    data = results["trends"]["data"]
    if not data["sufficient_history"]:
        return Answer(
            plan.intent,
            False,
            f"Not enough history for a {data['granularity']} trend: at least "
            f"{data['min_periods']} periods with data are required.",
        )
    points = data["points"]
    first, last = points[0], points[-1]
    summary = (
        f"Average score moved from {pts(first['average_score'])} ({first['period'][:7]}) to "
        f"{pts(last['average_score'])} ({last['period'][:7]}) over {len(points)} "
        f"{data['granularity']}s; the latest change was {pct(data['last_change'])}."
    )
    overlap = (
        first["ci95"]
        and last["ci95"]
        and first["ci95"][0] <= last["ci95"][1]
        and last["ci95"][0] <= first["ci95"][1]
    )
    caveats = []
    if overlap:
        caveats.append(
            "The 95 % intervals of the first and last period overlap: the change may be noise."
        )
    return Answer(
        plan.intent,
        True,
        summary,
        [
            Fact(
                "score.mean",
                f"Average score {first['period'][:7]}",
                first["average_score"],
                n=first["attempts"],
            ),
            Fact(
                "score.mean",
                f"Average score {last['period'][:7]}",
                last["average_score"],
                n=last["attempts"],
            ),
            Fact("trend.last_change", "Latest period change", data["last_change"]),
        ],
        _table(
            ["period", "average_score", "ci95_low", "ci95_high", "attempts"],
            [
                [p["period"][:7], p["average_score"], *(p["ci95"] or [None, None]), p["attempts"]]
                for p in points
            ],
        ),
        {
            "type": "line",
            "x": [p["period"][:7] for p in points],
            "series": [
                {"name": "average_score", "data": [p["average_score"] for p in points]},
                {"name": "ci95_low", "data": [(p["ci95"] or [None])[0] for p in points]},
                {"name": "ci95_high", "data": [(p["ci95"] or [None, None])[1] for p in points]},
            ],
        },
        caveats,
    )


def _subject_improvement(results: Results, plan: Plan) -> Answer:
    subjects = [s for s in results["subjects"]["data"] if s["improvement_last_period"] is not None]
    if not subjects:
        return Answer(plan.intent, False, "No subject has two months of data in scope.")
    subjects.sort(key=lambda s: s["improvement_last_period"], reverse=True)
    best = subjects[0]
    summary = (
        f"{best['subject']} improved most: {pct(best['improvement_last_period'])} change of the "
        f"average score over its last two months (now {pts(best['average_score'])} overall). "
        + " ".join(f"{s['subject']}: {pct(s['improvement_last_period'])}." for s in subjects[1:])
    )
    return Answer(
        plan.intent,
        True,
        summary,
        [
            Fact("subject.improvement", s["subject"], s["improvement_last_period"], n=s["attempts"])
            for s in subjects
        ],
        _table(
            ["subject", "improvement_last_period", "average_score", "attempts", "months"],
            [
                [
                    s["subject"],
                    s["improvement_last_period"],
                    s["average_score"],
                    s["attempts"],
                    s["periods"],
                ]
                for s in subjects
            ],
        ),
        {
            "type": "bar",
            "x": [s["subject"] for s in subjects],
            "series": [
                {"name": "improvement", "data": [s["improvement_last_period"] for s in subjects]}
            ],
        },
        ["Improvement compares only the last two months and carries no confidence interval."],
    )


def _reliability(results: Results, plan: Plan) -> Answer:
    envelope = results["overview"]
    data = envelope["data"]
    suppression = envelope["suppression"] or {"cells": 0, "suppressed": 0}
    questions = results["questions_hardest"]["data"]
    calibrated = sum(1 for q in questions if q["calibration_status"] == "calibrated")
    ci = data["ci95"]
    half = (ci[1] - ci[0]) / 2 if ci else None
    hidden = suppression["suppressed"] / suppression["cells"] if suppression["cells"] else 0.0
    parts = [
        f"Results rest on {data['attempts']} attempts; the average score "
        f"{pts(data['average_score'])} has a 95 % margin of ±{pts(half)} points",
        f"{pct(hidden)} of data cells are hidden by privacy suppression",
        f"data quality score {pts(data['data_quality_score'])}",
        f"{calibrated} of {len(questions)} questions are Rasch-calibrated"
        if calibrated
        else "no Rasch calibration is deployed, so item-level uncertainty is unknown",
    ]
    caveats = []
    if half is not None and half > 5:
        caveats.append("Margin above 5 points: treat differences as indicative only.")
    if hidden > 0.2:
        caveats.append("Over 20 % of cells are suppressed: small groups are not represented.")
    if data.get("newer_version_pending_review"):
        caveats.append("A newer dataset version is waiting for review; figures may change.")
    return Answer(
        plan.intent,
        True,
        "; ".join(parts) + ".",
        [
            Fact("attempts.total", "Attempts", data["attempts"]),
            Fact("score.ci95", "95 % interval of the average score", ci, n=data["attempts"]),
            Fact("data.quality_score", "Data quality score", data["data_quality_score"]),
            Fact(
                "question.calibration_status", "Calibrated questions", calibrated, n=len(questions)
            ),
        ],
        caveats=caveats,
    )


def _statistical_support(results: Results, plan: Plan) -> Answer:
    subjects = [s for s in results["subjects"]["data"] if s["ci95"]]
    supported: list[str] = []
    unsupported: list[str] = []
    for a, b in combinations(subjects, 2):
        separate = a["ci95"][1] < b["ci95"][0] or b["ci95"][1] < a["ci95"][0]
        hi, lo = (a, b) if (a["average_score"] or 0) >= (b["average_score"] or 0) else (b, a)
        text = f"{hi['subject']} > {lo['subject']}"
        (supported if separate else unsupported).append(text)
    trend = results["trends"]["data"]
    summary = (
        f"Supported (non-overlapping 95 % intervals): {', '.join(supported) or 'none'}. "
        f"Not supported: {', '.join(unsupported) or 'none'}. "
        + (
            "Enough history for a trend."
            if trend["sufficient_history"]
            else f"Trend claims are not supported (fewer than {trend['min_periods']} periods)."
        )
    )
    return Answer(
        plan.intent,
        True,
        summary,
        [Fact("score.ci95", s["subject"], s["ci95"], n=s["attempts"]) for s in subjects],
        _table(
            ["subject", "average_score", "ci95_low", "ci95_high", "attempts"],
            [[s["subject"], s["average_score"], *s["ci95"], s["attempts"]] for s in subjects],
        ),
        None,
        [
            "Non-overlapping intervals is a conservative check; with many comparisons some "
            "differences can still arise by chance. Use the Research module for formal tests.",
        ],
    )


def _overview(results: Results, plan: Plan) -> Answer:
    d = results["overview"]["data"]
    summary = (
        f"{d['attempts']} attempts on {d['assessments']} assessments across "
        f"{d['subjects_covered']} subjects and {d['topics_analyzed']} topics "
        f"({d['first_period'] or '?'} to {d['last_period'] or '?'}). Average score "
        f"{pts(d['average_score'])} (95 % interval {d['ci95']}), completion rate "
        f"{pct(d['completion_rate'])}."
    )
    return Answer(
        plan.intent,
        True,
        summary,
        [
            Fact("attempts.total", "Attempts", d["attempts"]),
            Fact("assessments.count", "Assessments", d["assessments"]),
            Fact("score.mean", "Average score", d["average_score"], n=d["attempts"]),
            Fact("score.ci95", "95 % interval", d["ci95"], n=d["attempts"]),
            Fact("completion.rate", "Completion rate", d["completion_rate"]),
            Fact("topics.analyzed", "Topics analyzed", d["topics_analyzed"]),
        ],
    )


def _learning_patterns(results: Results, plan: Plan) -> Answer:
    return Answer(
        plan.intent,
        False,
        "This cannot be answered reliably from the available data. Correlating learning "
        "patterns with outcomes needs learner-level behaviour over time, while the approved "
        "analytics layer holds only privacy-suppressed aggregates. Comparisons between groups "
        "(subjects, grades, assessment types) are available in the Research module.",
    )


def _unknown(results: Results, plan: Plan) -> Answer:
    examples = [e for t in TEMPLATES.values() for e in t.examples[:1]]
    return Answer(
        plan.intent,
        False,
        "I can only answer questions with an approved analysis plan. Try: " + " | ".join(examples),
    )


COMPOSERS: dict[Intent, Callable[[Results, Plan], Answer]] = {
    Intent.TOPIC_STRUGGLE: _topic_struggle,
    Intent.PERSISTENT_GAPS: _persistent_gaps,
    Intent.ITEM_REVIEW: _item_review,
    Intent.LOW_DISCRIMINATION: _low_discrimination,
    Intent.TREND: _trend,
    Intent.SUBJECT_IMPROVEMENT: _subject_improvement,
    Intent.RELIABILITY: _reliability,
    Intent.STATISTICAL_SUPPORT: _statistical_support,
    Intent.OVERVIEW: _overview,
    Intent.LEARNING_PATTERNS: _learning_patterns,
    Intent.UNKNOWN: _unknown,
}


def compose(results: Results, plan: Plan) -> Answer:
    answer = COMPOSERS[plan.intent](results, plan)
    for fact in answer.facts:  # results are validated against the plan's governed metrics
        if fact.metric not in plan.metrics:
            raise ValueError(f"fact uses metric {fact.metric} outside the plan")
    return answer
