"""EduAnalytics queries (docs/ANALYTICS_METRICS.md).

Reads ONLY gold cells of the published (newest approved) dataset version of one
organization, and only non-suppressed cells enter any aggregate. Never touches silver.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.core.errors import NotFoundError
from eduintel.modules.analytics.metrics import (
    ScoreSums,
    approx_median,
    classify_topics,
    completion_rate,
    confidence_interval,
    mean,
    r,
    rate,
    relative_change,
    stddev,
)
from eduintel.modules.data_sources.models import LabelKind
from eduintel.modules.data_sources.service import labels_for
from eduintel.modules.datasets.models import DatasetVersion
from eduintel.modules.datasets.service import published_version
from eduintel.modules.identity.principal import Principal
from eduintel.modules.identity.rbac import Permission
from eduintel.modules.ingestion.models import ImportJob, JobStatus
from eduintel.modules.ml.service import FIT_RANGE, deployed_calibration, item_id
from eduintel.modules.warehouse.gold import GOLD_DATASET, RT_BOUNDS_MS

Granularity = Literal["month", "quarter", "year"]
MIN_TREND_PERIODS = 3

# Response-weighted mean of monthly median response times. Months whose median is NULL
# (no measured time, eduexport G1) are left out of numerator AND denominator; counting
# their responses in the denominator would pull the result towards zero.
RESPONSE_TIME_EXPR = (
    "sumIf(median_response_time_ms * responses, median_response_time_ms IS NOT NULL) / "
    "nullIf(sumIf(responses, median_response_time_ms IS NOT NULL), 0)"
)

# Filters each cell table can honour (the others are reported as ignored).
_SUPPORTED: dict[str, frozenset[str]] = {
    "performance_cells": frozenset({"date", "subject", "grade", "assessment_type"}),
    "assessment_cells": frozenset({"date", "subject", "assessment_type"}),
    "topic_cells": frozenset({"date", "subject", "grade", "assessment_type", "topic"}),
    "question_cells": frozenset({"date", "subject", "topic"}),
    "question_cells_v2": frozenset({"date", "subject", "topic"}),
}


@dataclass(frozen=True, slots=True)
class Filters:
    organization_id: uuid.UUID
    synthetic: bool = False
    date_from: date | None = None
    date_to: date | None = None
    subject_id: uuid.UUID | None = None
    grade: int | None = None
    assessment_type: str | None = None
    topic_id: uuid.UUID | None = None

    def active(self) -> set[str]:
        names = {
            "date": self.date_from or self.date_to,
            "subject": self.subject_id,
            "grade": self.grade is not None,
            "assessment_type": self.assessment_type,
            "topic": self.topic_id,
        }
        return {k for k, v in names.items() if v}


@dataclass(frozen=True, slots=True)
class Scope:
    filters: Filters
    version: DatasetVersion
    k: int
    # Extra disclosure control on top of the gold build (EduAPI uses k >= 20): cells with
    # fewer learners, or built before learner counts existed, are treated as suppressed.
    min_learners: int = 0


class Analytics:
    def __init__(self, session: AsyncSession, clickhouse: Any, scope: Scope) -> None:
        self.session = session
        self.ch = clickhouse
        self.scope = scope
        self.ignored: set[str] = set()
        self._labels: dict[LabelKind, dict[uuid.UUID, str]] = {}

    # ------------------------------------------------------------------ plumbing

    def _where(self, table: str, *, include_suppressed: bool = False) -> tuple[str, dict[str, Any]]:
        f = self.scope.filters
        clauses = [
            "organization_id = {org:UUID}",
            "is_synthetic = {synthetic:Bool}",
            "dataset_version = {version:UInt32}",
        ]
        params: dict[str, Any] = {
            "org": f.organization_id,
            "synthetic": f.synthetic,
            "version": self.scope.version.version,
        }
        supported = _SUPPORTED[table]
        self.ignored |= f.active() - supported
        if "date" in supported and f.date_from:
            clauses.append("period >= toStartOfMonth({date_from:Date})")
            params["date_from"] = f.date_from
        if "date" in supported and f.date_to:
            clauses.append("period <= {date_to:Date}")
            params["date_to"] = f.date_to
        if "subject" in supported and f.subject_id:
            clauses.append("subject_id = {subject:UUID}")
            params["subject"] = f.subject_id
        if "grade" in supported and f.grade is not None:
            clauses.append("grade_level = {grade:UInt8}")
            params["grade"] = f.grade
        if "assessment_type" in supported and f.assessment_type:
            clauses.append("assessment_type = {atype:String}")
            params["atype"] = f.assessment_type
        if "topic" in supported and f.topic_id:
            clauses.append("topic_id = {topic:UUID}")
            params["topic"] = f.topic_id
        if not include_suppressed:
            clauses.append("NOT suppressed")
            if self.scope.min_learners:
                clauses.append("ifNull(learners, 0) >= {min_learners:UInt32}")
                params["min_learners"] = self.scope.min_learners
        return " AND ".join(clauses), params

    async def _rows(self, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        result = await self.ch.query(sql, parameters=params)
        return list(result.named_results())

    async def _label(self, kind: LabelKind, entity_id: uuid.UUID | None) -> str:
        if entity_id is None:
            return "Unassigned"
        if kind not in self._labels:
            self._labels[kind] = await labels_for(
                self.session, organization_id=self.scope.filters.organization_id, kind=kind
            )
        return self._labels[kind].get(entity_id, str(entity_id)[:8])

    async def _suppressed(self, table: str) -> dict[str, int]:
        where, params = self._where(table, include_suppressed=True)
        params["min_learners"] = self.scope.min_learners
        rows = await self._rows(
            "SELECT count() AS cells, countIf(suppressed OR ifNull(learners, 0) < "
            f"{{min_learners:UInt32}}) AS suppressed FROM ei_gold.{table} WHERE {where}",
            params,
        )
        return {"cells": int(rows[0]["cells"]), "suppressed": int(rows[0]["suppressed"])}

    def envelope(self, data: Any, suppression: dict[str, int] | None = None) -> dict[str, Any]:
        v = self.scope.version
        return {
            "organization_id": str(self.scope.filters.organization_id),
            "synthetic": self.scope.filters.synthetic,
            "dataset_version": v.version,
            "dataset_version_id": str(v.id),
            "published_at": v.reviewed_at.isoformat() if v.reviewed_at else None,
            "k_threshold": max(self.scope.k, self.scope.min_learners),
            "suppression": suppression,
            "ignored_filters": sorted(self.ignored),
            "data": data,
        }

    # ------------------------------------------------------------------ helpers

    _SCORE_COLUMNS = (
        "sum(attempts) AS n, sum(score_sum) AS s, sum(score_sq_sum) AS s2, "
        "sum(questions_total) AS qt, sum(unanswered_total) AS ut"
    )

    @staticmethod
    def _sums(row: dict[str, Any]) -> ScoreSums:
        return ScoreSums(
            int(row["n"] or 0),
            float(row["s"] or 0),
            float(row["s2"] or 0),
            int(row["qt"] or 0),
            int(row["ut"] or 0),
        )

    @staticmethod
    def _score_block(sums: ScoreSums, buckets: list[int] | None = None) -> dict[str, Any]:
        ci = confidence_interval(sums)
        block: dict[str, Any] = {
            "attempts": sums.n,
            "average_score": r(mean(sums)),
            "stddev": r(stddev(sums)),
            "ci95": [r(ci[0]), r(ci[1])] if ci else None,
            "completion_rate": r(completion_rate(sums), 4),
        }
        if buckets is not None:
            block["median_score_approx"] = r(approx_median(buckets))
            block["score_distribution"] = [int(b) for b in buckets]
        return block

    # ------------------------------------------------------------------ views

    async def overview(self) -> dict[str, Any]:
        where, params = self._where("performance_cells")
        perf = (
            await self._rows(
                f"SELECT {self._SCORE_COLUMNS}, uniqExact(subject_id) AS subjects, "
                f"sumForEach(score_buckets) AS buckets, min(period) AS first_period, "
                f"max(period) AS last_period, max(built_at) AS built_at "
                f"FROM ei_gold.performance_cells WHERE {where}",
                params,
            )
        )[0]
        twhere, tparams = self._where("topic_cells")
        topics = (
            await self._rows(
                "SELECT uniqExactIf(topic_id, topic_id IS NOT NULL) AS topics "
                f"FROM ei_gold.topic_cells WHERE {twhere}",
                tparams,
            )
        )[0]
        awhere, aparams = self._where("assessment_cells")
        assessments = (
            await self._rows(
                "SELECT uniqExact(assessment_id) AS assessments "
                f"FROM ei_gold.assessment_cells WHERE {awhere}",
                aparams,
            )
        )[0]
        sums = self._sums(perf)
        jobs = await self._job_stats()
        has_data = sums.n > 0
        data = {
            **self._score_block(sums, list(perf["buckets"]) or [0] * 10),
            "assessments": int(assessments["assessments"]),
            "subjects_covered": int(perf["subjects"]),
            "topics_analyzed": int(topics["topics"]),
            "first_period": perf["first_period"].isoformat() if has_data else None,
            "last_period": perf["last_period"].isoformat() if has_data else None,
            "gold_built_at": perf["built_at"].isoformat() if has_data else None,
            **jobs,
        }
        return self.envelope(data, await self._suppressed("performance_cells"))

    async def _job_stats(self) -> dict[str, Any]:
        f = self.scope.filters
        row = (
            await self.session.execute(
                select(
                    func.coalesce(func.sum(ImportJob.accepted_rows), 0),
                    func.coalesce(func.sum(ImportJob.total_rows), 0),
                    func.max(ImportJob.finished_at),
                ).where(
                    ImportJob.organization_id == f.organization_id,
                    ImportJob.is_synthetic == f.synthetic,
                    ImportJob.status.in_(
                        [JobStatus.COMPLETED.value, JobStatus.PARTIALLY_COMPLETED.value]
                    ),
                )
            )
        ).one()
        accepted, total, last = int(row[0] or 0), int(row[1] or 0), row[2]
        newer = await self.session.scalar(
            select(func.count())
            .select_from(DatasetVersion)
            .where(
                DatasetVersion.dataset_id == self.scope.version.dataset_id,
                DatasetVersion.version > self.scope.version.version,
                DatasetVersion.privacy_status == "pending_review",
            )
        )
        return {
            "processed_records": accepted,
            "data_quality_score": r(100 * accepted / total if total else None),
            "last_import_at": last.isoformat() if isinstance(last, datetime) else None,
            "newer_version_pending_review": bool(newer),
        }

    async def trends(self, granularity: Granularity) -> dict[str, Any]:
        bucket = {
            "month": "period",
            "quarter": "toStartOfQuarter(period)",
            "year": "toStartOfYear(period)",
        }[granularity]
        where, params = self._where("performance_cells")
        rows = await self._rows(
            f"SELECT {bucket} AS p, {self._SCORE_COLUMNS}, sumForEach(score_buckets) AS buckets "
            f"FROM ei_gold.performance_cells WHERE {where} GROUP BY p ORDER BY p",
            params,
        )
        points = [
            {
                "period": row["p"].isoformat(),
                **self._score_block(self._sums(row), list(row["buckets"])),
            }
            for row in rows
        ]
        sufficient = len(points) >= MIN_TREND_PERIODS
        change = None
        if sufficient:
            change = relative_change(points[-1]["average_score"], points[-2]["average_score"])
        data = {
            "granularity": granularity,
            "sufficient_history": sufficient,
            "min_periods": MIN_TREND_PERIODS,
            "points": points if sufficient else [],
            "last_change": r(change, 4),
        }
        return self.envelope(data, await self._suppressed("performance_cells"))

    async def subjects(self) -> dict[str, Any]:
        where, params = self._where("performance_cells")
        rows = await self._rows(
            f"SELECT subject_id, {self._SCORE_COLUMNS}, sumForEach(score_buckets) AS buckets "
            f"FROM ei_gold.performance_cells WHERE {where} GROUP BY subject_id",
            params,
        )
        periods = await self._rows(
            f"SELECT subject_id, period, {self._SCORE_COLUMNS} "
            f"FROM ei_gold.performance_cells WHERE {where} "
            "GROUP BY subject_id, period ORDER BY subject_id, period",
            params,
        )
        by_subject: dict[uuid.UUID, list[float | None]] = defaultdict(list)
        for row in periods:
            by_subject[row["subject_id"]].append(mean(self._sums(row)))
        items = []
        for row in rows:
            series = by_subject[row["subject_id"]]
            change = relative_change(series[-1], series[-2]) if len(series) >= 2 else None
            items.append(
                {
                    "subject_id": str(row["subject_id"]),
                    "subject": await self._label(LabelKind.SUBJECT, row["subject_id"]),
                    **self._score_block(self._sums(row), list(row["buckets"])),
                    "periods": len(series),
                    "improvement_last_period": r(change, 4),
                }
            )
        items.sort(key=lambda i: i["subject"])
        return self.envelope(items, await self._suppressed("performance_cells"))

    async def subject_detail(self, subject_id: uuid.UUID) -> dict[str, Any]:
        self.scope = replace(self.scope, filters=replace(self.scope.filters, subject_id=subject_id))
        where, params = self._where("performance_cells")
        by_period = await self._rows(
            f"SELECT period, {self._SCORE_COLUMNS}, sumForEach(score_buckets) AS buckets "
            f"FROM ei_gold.performance_cells WHERE {where} GROUP BY period ORDER BY period",
            params,
        )
        by_grade = await self._rows(
            f"SELECT grade_level, {self._SCORE_COLUMNS} FROM ei_gold.performance_cells "
            f"WHERE {where} GROUP BY grade_level ORDER BY grade_level",
            params,
        )
        by_type = await self._rows(
            f"SELECT assessment_type, {self._SCORE_COLUMNS} FROM ei_gold.performance_cells "
            f"WHERE {where} GROUP BY assessment_type ORDER BY assessment_type",
            params,
        )
        topics = await self.topics()
        questions = await self.questions(limit=10, order="hardest")
        data = {
            "subject_id": str(subject_id),
            "subject": await self._label(LabelKind.SUBJECT, subject_id),
            "by_period": [
                {
                    "period": p["period"].isoformat(),
                    **self._score_block(self._sums(p), list(p["buckets"])),
                }
                for p in by_period
            ],
            "by_grade": [
                {"grade_level": g["grade_level"], **self._score_block(self._sums(g))}
                for g in by_grade
            ],
            "by_assessment_type": [
                {"assessment_type": t["assessment_type"], **self._score_block(self._sums(t))}
                for t in by_type
            ],
            "topics": topics["data"],
            "hardest_questions": questions["data"],
        }
        return self.envelope(data, await self._suppressed("performance_cells"))

    async def topics(self) -> dict[str, Any]:
        where, params = self._where("topic_cells")
        rows = await self._rows(
            "SELECT subject_id, topic_id, sum(responses) AS n, sum(correct) AS c, "
            "sum(incorrect) AS i, sum(unanswered) AS u "
            f"FROM ei_gold.topic_cells WHERE {where} GROUP BY subject_id, topic_id",
            params,
        )
        progress = await self._rows(
            "SELECT topic_id, period, sum(responses) AS n, sum(correct) AS c "
            f"FROM ei_gold.topic_cells WHERE {where} GROUP BY topic_id, period "
            "ORDER BY topic_id, period",
            params,
        )
        series: dict[uuid.UUID | None, list[dict[str, Any]]] = defaultdict(list)
        for p in progress:
            series[p["topic_id"]].append(
                {
                    "period": p["period"].isoformat(),
                    "correct_rate": r(rate(int(p["c"]), int(p["n"])), 4),
                }
            )
        qwhere, qparams = self._where("question_cells")
        mistakes = await self._rows(
            "SELECT topic_id, question_id, sum(responses) AS n, sum(incorrect) AS i "
            f"FROM ei_gold.question_cells WHERE {qwhere} GROUP BY topic_id, question_id",
            qparams,
        )
        worst: dict[uuid.UUID | None, list[tuple[float, uuid.UUID]]] = defaultdict(list)
        for m in mistakes:
            share = rate(int(m["i"]), int(m["n"]))
            if share is not None:
                worst[m["topic_id"]].append((share, m["question_id"]))
        rates = {
            str(row["topic_id"]): rate(int(row["c"]), int(row["n"])) for row in rows if row["n"]
        }
        classes = classify_topics({k: v for k, v in rates.items() if v is not None})
        items = []
        for row in rows:
            n = int(row["n"])
            top = sorted(worst[row["topic_id"]], reverse=True)[:3]
            items.append(
                {
                    "topic_id": str(row["topic_id"]) if row["topic_id"] else None,
                    "topic": await self._label(LabelKind.TOPIC, row["topic_id"]),
                    "subject_id": str(row["subject_id"]),
                    "subject": await self._label(LabelKind.SUBJECT, row["subject_id"]),
                    "responses": n,
                    "correct_rate": r(rate(int(row["c"]), n), 4),
                    "incorrect_rate": r(rate(int(row["i"]), n), 4),
                    "completion_rate": r(1 - int(row["u"]) / n if n else None, 4),
                    "strength": classes.get(str(row["topic_id"]), "typical"),
                    "progress": series[row["topic_id"]],
                    "common_mistakes": [
                        {
                            "question_id": str(q),
                            "question": await self._label(LabelKind.QUESTION, q),
                            "incorrect_rate": r(share, 4),
                        }
                        for share, q in top
                    ],
                }
            )
        items.sort(key=lambda i: (i["correct_rate"] is None, i["correct_rate"] or 0))
        return self.envelope(items, await self._suppressed("topic_cells"))

    async def _has_v2(self) -> bool:
        where, params = self._where("question_cells_v2", include_suppressed=True)
        rows = await self._rows(
            f"SELECT count() AS n FROM ei_gold.question_cells_v2 WHERE {where}", params
        )
        return int(rows[0]["n"]) > 0

    async def questions(
        self,
        *,
        limit: int = 200,
        order: Literal["hardest", "easiest", "discrimination"] = "hardest",
    ) -> dict[str, Any]:
        v2 = await self._has_v2()
        table = "question_cells_v2" if v2 else "question_cells"
        where, params = self._where(table)
        if v2:
            # G4: one row per (question, content version); response time from the merged
            # histogram of measured answers only (G1).
            rows = await self._rows(
                "SELECT question_id, question_version, any(subject_id) AS subj, "
                "any(topic_id) AS topic, sum(responses) AS n, sum(correct) AS c, "
                "sum(incorrect) AS i, sum(unanswered) AS u, sum(timed_responses) AS timed, "
                "sumForEach(response_time_buckets) AS rt_buckets, "
                "sumIf(discrimination_index * responses, discrimination_index IS NOT NULL) / "
                "nullIf(sumIf(responses, discrimination_index IS NOT NULL), 0) AS disc "
                f"FROM ei_gold.question_cells_v2 WHERE {where} "
                "GROUP BY question_id, question_version",
                params,
            )
        else:
            rows = await self._rows(
                "SELECT question_id, 0 AS question_version, any(subject_id) AS subj, "
                "any(topic_id) AS topic, sum(responses) AS n, sum(correct) AS c, "
                "sum(incorrect) AS i, sum(unanswered) AS u, NULL AS timed, [] AS rt_buckets, "
                f"{RESPONSE_TIME_EXPR} AS rt, "
                "sumIf(discrimination_index * responses, discrimination_index IS NOT NULL) / "
                "nullIf(sumIf(responses, discrimination_index IS NOT NULL), 0) AS disc "
                f"FROM ei_gold.question_cells WHERE {where} GROUP BY question_id",
                params,
            )
        versions_per_question: dict[Any, int] = defaultdict(int)
        for row in rows:
            versions_per_question[row["question_id"]] += 1
        calibration = await deployed_calibration(
            self.session,
            organization_id=self.scope.filters.organization_id,
            is_synthetic=self.scope.filters.synthetic,
        )
        items: list[dict[str, Any]] = []
        for row in rows:
            n = int(row["n"])
            version = int(row["question_version"] or 0)
            item = calibration.get(item_id(row["question_id"], version))
            correct = rate(int(row["c"]), n)
            disc = None if row["disc"] is None else float(row["disc"])
            flags = []
            if correct is not None and correct > 0.95:
                flags.append("too_easy")
            if correct is not None and correct < 0.2:
                flags.append("too_hard")
            if disc is not None and disc < 0.2:
                flags.append("low_discrimination")
            label = await self._label(LabelKind.QUESTION, row["question_id"])
            if version and versions_per_question[row["question_id"]] > 1:
                label = f"{label} (v{version})"
            timed = None if row.get("timed") is None else int(row["timed"])
            if v2:
                response_time = (
                    approx_rt_median(list(row["rt_buckets"]))
                    if timed and timed >= MIN_TIMED_RESPONSES
                    else None
                )
            else:
                response_time = None if row["rt"] is None else float(row["rt"])
            items.append(
                {
                    "question_id": str(row["question_id"]),
                    "question_version": version or None,
                    "content_changed": versions_per_question[row["question_id"]] > 1,
                    "question": label,
                    "subject": await self._label(LabelKind.SUBJECT, row["subj"]),
                    "topic": await self._label(LabelKind.TOPIC, row["topic"]),
                    "responses": n,
                    "correct_rate": r(correct, 4),
                    "unanswered_rate": r(rate(int(row["u"]), n), 4),
                    "response_time_ms_approx": int(response_time) if response_time else None,
                    "timed_share": r(rate(timed, n), 4) if timed is not None else None,
                    "discrimination_index": r(disc, 3),
                    "irt_difficulty": r(item.difficulty, 3) if item else None,
                    "irt_standard_error": r(item.standard_error, 3) if item else None,
                    "calibration_status": _calibration_status(item),
                    "flags": flags,
                }
            )
        if order == "discrimination":
            items.sort(
                key=lambda i: (i["discrimination_index"] is None, i["discrimination_index"] or 0)
            )
        else:
            items.sort(
                key=lambda i: i["correct_rate"] if i["correct_rate"] is not None else 1.0,
                reverse=order == "easiest",
            )
        return self.envelope(items[:limit], await self._suppressed(table))

    async def assessments(self) -> dict[str, Any]:
        where, params = self._where("assessment_cells")
        rows = await self._rows(
            f"SELECT assessment_id, any(subject_id) AS subj, "
            f"any(assessment_type) AS atype, {self._SCORE_COLUMNS}, "
            "sum(duration_sum) AS dur, sumForEach(score_buckets) AS buckets, "
            "min(period) AS first_period, max(period) AS last_period "
            f"FROM ei_gold.assessment_cells WHERE {where} GROUP BY assessment_id",
            params,
        )
        items = []
        for row in rows:
            sums = self._sums(row)
            avg = mean(sums)
            items.append(
                {
                    "assessment_id": str(row["assessment_id"]),
                    "assessment": await self._label(LabelKind.ASSESSMENT, row["assessment_id"]),
                    "subject": await self._label(LabelKind.SUBJECT, row["subj"]),
                    "assessment_type": row["atype"],
                    **self._score_block(sums, list(row["buckets"])),
                    "difficulty_index": r(avg / 100 if avg is not None else None, 3),
                    "average_duration_s": r(float(row["dur"]) / sums.n if sums.n else None, 0),
                    "first_period": row["first_period"].isoformat(),
                    "last_period": row["last_period"].isoformat(),
                }
            )
        items.sort(key=lambda i: (i["subject"], i["assessment"]))
        return self.envelope(items, await self._suppressed("assessment_cells"))

    async def activity(self) -> dict[str, Any]:
        """Distinct active learners and attempts per month and over the whole range, across
        all subjects, grades and types. ``available`` is false for gold builds made before
        activity cells existed (unavailable is not zero)."""
        v = self.scope.version.version
        f = self.scope.filters
        rows = await self._rows(
            "SELECT period, suppressed, learners, attempts FROM ei_gold.activity_cells "
            "WHERE organization_id = {org:UUID} AND is_synthetic = {synthetic:Bool} "
            "AND dataset_version = {version:UInt32} ORDER BY period",
            {"org": f.organization_id, "synthetic": f.synthetic, "version": v},
        )
        if not rows:
            return {
                "dataset_version": v,
                "available": False,
                "message": "This gold version was built before active-learner counts; "
                "the next import or rebuild adds them.",
            }

        def cell(r: dict[str, Any]) -> dict[str, Any]:
            hidden = bool(r["suppressed"])
            return {
                "suppressed": hidden,
                "learners": None if hidden else r["learners"],
                "attempts": None if hidden else r["attempts"],
            }

        total = next((r for r in rows if r["period"] == WHOLE_RANGE), None)
        months = [
            {"period": r["period"].isoformat(), **cell(r)}
            for r in rows
            if r["period"] != WHOLE_RANGE
            and (f.date_from is None or r["period"] >= f.date_from.replace(day=1))
            and (f.date_to is None or r["period"] <= f.date_to)
        ]
        return {
            "dataset_version": v,
            "available": True,
            "scope": "all subjects, grades and assessment types; date filters apply to months",
            "total": cell(total) if total else None,
            "months": months,
            "suppressed_months": sum(1 for m in months if m["suppressed"]),
        }

    async def filter_options(self) -> dict[str, Any]:
        where, params = self._where("performance_cells")
        perf = await self._rows(
            "SELECT groupUniqArray(subject_id) AS subjects, groupUniqArray(grade_level) AS grades, "
            "groupUniqArray(assessment_type) AS types, min(period) AS first, max(period) AS last, "
            f"count() AS cells FROM ei_gold.performance_cells WHERE {where}",
            params,
        )
        twhere, tparams = self._where("topic_cells")
        topics = await self._rows(
            "SELECT DISTINCT subject_id, topic_id FROM ei_gold.topic_cells "
            f"WHERE {twhere} AND topic_id IS NOT NULL",
            tparams,
        )
        row = perf[0]
        data = {
            "subjects": sorted(
                [
                    {"id": str(s), "label": await self._label(LabelKind.SUBJECT, s)}
                    for s in row["subjects"]
                ],
                key=lambda x: x["label"],
            ),
            "grades": sorted(int(g) for g in row["grades"]),
            "assessment_types": sorted(row["types"]),
            "topics": sorted(
                [
                    {
                        "id": str(t["topic_id"]),
                        "subject_id": str(t["subject_id"]),
                        "label": await self._label(LabelKind.TOPIC, t["topic_id"]),
                    }
                    for t in topics
                ],
                key=lambda x: x["label"],
            ),
            "first_period": row["first"].isoformat() if row["cells"] else None,
            "last_period": row["last"].isoformat() if row["cells"] else None,
        }
        return self.envelope(data)


_GROUPABLE: dict[str, frozenset[str]] = {
    "performance_cells": frozenset({"grade_level", "assessment_type", "subject_id", "period"}),
    "topic_cells": frozenset(
        {"grade_level", "assessment_type", "subject_id", "topic_id", "period"}
    ),
}


async def grouped_scores(engine: Analytics, dimension: str) -> list[dict[str, Any]]:
    """Per-group n, sum and sum of squares of normalized scores (non-suppressed cells)."""
    if dimension not in _GROUPABLE["performance_cells"]:
        raise ValueError(f"cannot group scores by {dimension}")
    where, params = engine._where("performance_cells")
    return await engine._rows(
        f"SELECT toString({dimension}) AS key, sum(attempts) AS n, sum(score_sum) AS s, "
        f"sum(score_sq_sum) AS s2 FROM ei_gold.performance_cells WHERE {where} "
        "GROUP BY key ORDER BY key",
        params,
    )


async def grouped_correct(engine: Analytics, dimension: str) -> list[dict[str, Any]]:
    """Per-group responses and correct answers (non-suppressed topic cells)."""
    if dimension not in _GROUPABLE["topic_cells"]:
        raise ValueError(f"cannot group responses by {dimension}")
    where, params = engine._where("topic_cells")
    return await engine._rows(
        f"SELECT toString({dimension}) AS key, sum(responses) AS n, sum(correct) AS c "
        f"FROM ei_gold.topic_cells WHERE {where} GROUP BY key ORDER BY key",
        params,
    )


MIN_TIMED_RESPONSES = 30  # below this, a response-time median is not reported


def approx_rt_median(buckets: list[int]) -> float | None:
    """Median response time (ms) interpolated inside the histogram bucket holding the
    50th percentile; the open last bucket reports its lower bound."""
    total = sum(buckets)
    if not total:
        return None
    edges = (0, *RT_BOUNDS_MS)
    half, seen = total / 2, 0
    for index, count in enumerate(buckets):
        if count and seen + count >= half:
            if index >= len(RT_BOUNDS_MS):
                return float(RT_BOUNDS_MS[-1])
            low, high = edges[index], RT_BOUNDS_MS[index]
            return low + (half - seen) / count * (high - low)
        seen += count
    return float(RT_BOUNDS_MS[-1])


def _calibration_status(item: Any) -> str:
    if item is None:
        return "uncalibrated"
    low, high = FIT_RANGE
    fits = low <= item.infit <= high and low <= item.outfit <= high
    return "calibrated" if fits else "misfit"


WHOLE_RANGE = date(1970, 1, 1)  # activity_cells row covering the whole range


async def data_status(
    session: AsyncSession, principal: Principal, clickhouse: Any, filters: Filters
) -> dict[str, Any]:
    """Freshness, import quality and suppression for an organization's data of one kind.
    Works before any version is approved. Counts only; no learner-level data."""
    from eduintel.modules.data_sources.models import DataSource  # noqa: PLC0415
    from eduintel.modules.sync.models import SyncState  # noqa: PLC0415
    from eduintel.modules.warehouse.gold import GOLD_TABLES  # noqa: PLC0415

    if not principal.has(Permission.GOLD_READ, filters.organization_id):
        raise NotFoundError("Organization not found")
    sources = (
        await session.scalars(
            select(DataSource).where(
                DataSource.organization_id == filters.organization_id,
                DataSource.is_synthetic == filters.synthetic,
            )
        )
    ).all()
    ids = [src.id for src in sources]
    jobs: dict[uuid.UUID, Any] = {}
    synced: dict[uuid.UUID, Any] = {}
    if ids:
        for row in await session.execute(
            select(
                ImportJob.source_id,
                func.count(),
                func.coalesce(func.sum(ImportJob.accepted_rows), 0),
                func.coalesce(func.sum(ImportJob.rejected_rows), 0),
                func.max(ImportJob.finished_at),
                func.count().filter(ImportJob.status == JobStatus.FAILED.value),
            )
            .where(ImportJob.source_id.in_(ids))
            .group_by(ImportJob.source_id)
        ):
            jobs[row[0]] = row
        for state_row in await session.execute(
            select(SyncState.source_id, func.max(SyncState.last_success_at))
            .where(SyncState.source_id.in_(ids))
            .group_by(SyncState.source_id)
        ):
            synced[state_row[0]] = state_row[1]

    def iso(value: Any) -> str | None:
        return value.isoformat() if value else None

    source_rows = []
    for src in sources:
        j = jobs.get(src.id)
        source_rows.append(
            {
                "name": src.name,
                "is_active": src.is_active,
                "quality": src.data_quality_status,
                "last_successful_sync_at": iso(src.last_successful_sync_at),
                "last_failed_sync_at": iso(src.last_failed_sync_at),
                "last_checkpoint_at": iso(synced.get(src.id)),
                "import_jobs": int(j[1]) if j else 0,
                "failed_jobs": int(j[5]) if j else 0,
                "accepted_rows": int(j[2]) if j else 0,
                "rejected_rows": int(j[3]) if j else 0,
                "last_import_at": iso(j[4]) if j else None,
            }
        )
    published = await published_version(
        session,
        organization_id=filters.organization_id,
        name=GOLD_DATASET,
        is_synthetic=filters.synthetic,
    )
    suppressed: dict[str, dict[str, int]] = {}
    built_at = None
    if published is not None:
        params = {
            "org": filters.organization_id,
            "synthetic": filters.synthetic,
            "version": published.version,
        }
        for table in GOLD_TABLES:
            result = await clickhouse.query(
                f"SELECT count(), countIf(suppressed), max(built_at) FROM ei_gold.{table} "
                "WHERE organization_id = {org:UUID} AND is_synthetic = {synthetic:Bool} "
                "AND dataset_version = {version:UInt32}",
                parameters=params,
            )
            cells, hidden, built = result.result_rows[0]
            if cells:
                suppressed[table] = {"cells": int(cells), "suppressed": int(hidden)}
                built_at = max(built_at, built) if built_at else built
    return {
        "organization_id": str(filters.organization_id),
        "synthetic": filters.synthetic,
        "sources": source_rows,
        "accepted_rows": sum(r["accepted_rows"] for r in source_rows),
        "rejected_rows": sum(r["rejected_rows"] for r in source_rows),
        "published_version": published.version if published else None,
        "published_at": iso(published.reviewed_at) if published else None,
        "gold_built_at": iso(built_at),
        "gold_cells": suppressed,
    }


async def open_scope(
    session: AsyncSession, principal: Principal, filters: Filters, k: int
) -> Scope | None:
    """Authorize and resolve the published version. ``None`` = nothing approved yet."""
    if not principal.has(Permission.GOLD_READ, filters.organization_id):
        raise NotFoundError("Organization not found")
    version = await published_version(
        session,
        organization_id=filters.organization_id,
        name=GOLD_DATASET,
        is_synthetic=filters.synthetic,
    )
    return Scope(filters, version, k) if version else None
