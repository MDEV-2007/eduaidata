"""EduResearch: catalog, projects, reproducible analyses, reports and governed exports.

Analyses read only approved gold versions (suppressed cells excluded) or registered model
versions. Each analysis is pinned to the version it ran on; that gold version is retained
while any analysis or export references it, so a re-run reproduces the same result hash.
"""

from __future__ import annotations

import hashlib
import io
import json
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

import polars as pl
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.core.config import Settings
from eduintel.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from eduintel.modules.analytics.service import (
    Analytics,
    Filters,
    Scope,
    grouped_correct,
    grouped_scores,
)
from eduintel.modules.audit.service import AuditContext, record
from eduintel.modules.data_sources.models import LabelKind
from eduintel.modules.datasets.models import Dataset, DatasetVersion, Layer, PrivacyStatus
from eduintel.modules.identity.principal import Principal
from eduintel.modules.identity.rbac import Permission
from eduintel.modules.ml.models import ModelVersion
from eduintel.modules.research import stats
from eduintel.modules.research.models import (
    ExportRequest,
    ExportStatus,
    ResearchAnalysis,
    ResearchProject,
)
from eduintel.modules.warehouse.gold import GOLD_DATASET, GOLD_TABLES

EXPORT_TTL = timedelta(days=7)

# --------------------------------------------------------------------------- specs


class SpecFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date_from: date | None = None
    date_to: date | None = None
    subject_id: uuid.UUID | None = None
    grade: int | None = Field(default=None, ge=0, le=12)
    assessment_type: str | None = Field(default=None, max_length=20)
    topic_id: uuid.UUID | None = None


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filters: SpecFilters = Field(default_factory=SpecFilters)


ScoreDimension = Literal["grade_level", "assessment_type", "subject_id", "period"]
ResponseDimension = Literal["grade_level", "assessment_type", "subject_id", "topic_id", "period"]


class GroupComparison(_Spec):
    type: Literal["group_comparison"]
    dimension: ScoreDimension
    group_a: str = Field(max_length=64)
    group_b: str = Field(max_length=64)


class Anova(_Spec):
    type: Literal["anova"]
    dimension: ScoreDimension


class ProportionComparison(_Spec):
    type: Literal["proportion_comparison"]
    dimension: ResponseDimension
    group_a: str = Field(max_length=64)
    group_b: str = Field(max_length=64)


class TrendTest(_Spec):
    type: Literal["trend_test"]


class Distribution(_Spec):
    type: Literal["distribution"]


class ModelEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())
    type: Literal["model_evaluation"]
    model_version_id: uuid.UUID


AnalysisSpec = Annotated[
    GroupComparison | Anova | ProportionComparison | TrendTest | Distribution | ModelEvaluation,
    Field(discriminator="type"),
]


class SpecEnvelope(BaseModel):
    spec: AnalysisSpec


def parse_spec(raw: dict[str, Any]) -> AnalysisSpec:
    return SpecEnvelope.model_validate({"spec": raw}).spec


def result_hash(result: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(result, sort_keys=True, default=str).encode()).hexdigest()


# --------------------------------------------------------------------------- access


def _can_read(principal: Principal, organization_id: uuid.UUID) -> bool:
    return principal.has(Permission.GOLD_READ, organization_id)


def _require_write(principal: Principal, organization_id: uuid.UUID) -> None:
    if not principal.has(Permission.DATASET_EXPORT_REQUEST, organization_id):
        raise PermissionDeniedError("Research requires dataset:export:request in this organization")


async def _project(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> ResearchProject:
    project = await session.get(ResearchProject, project_id)
    if project is None or not _can_read(principal, project.organization_id):
        raise NotFoundError("Project not found")
    return project


async def _gold_version(
    session: AsyncSession, project: ResearchProject, version_id: uuid.UUID | None
) -> DatasetVersion:
    """An approved gold version of the project's tenant and data kind (default: newest)."""
    stmt = (
        select(DatasetVersion)
        .join(Dataset, Dataset.id == DatasetVersion.dataset_id)
        .where(
            Dataset.organization_id == project.organization_id,
            Dataset.name == GOLD_DATASET,
            Dataset.layer == Layer.GOLD.value,
            Dataset.is_synthetic == project.is_synthetic,
            DatasetVersion.privacy_status == PrivacyStatus.APPROVED.value,
        )
        .order_by(DatasetVersion.version.desc())
    )
    if version_id is not None:
        stmt = stmt.where(DatasetVersion.id == version_id)
    version = await session.scalar(stmt.limit(1))
    if version is None:
        raise AppError("No approved gold version to analyse", code="no_approved_version")
    return version


# --------------------------------------------------------------------------- projects


async def create_project(
    session: AsyncSession,
    ctx: AuditContext,
    principal: Principal,
    *,
    organization_id: uuid.UUID,
    is_synthetic: bool,
    title: str,
    research_question: str,
) -> ResearchProject:
    _require_write(principal, organization_id)
    project = ResearchProject(
        id=uuid.uuid4(),
        organization_id=organization_id,
        is_synthetic=is_synthetic,
        title=title.strip(),
        research_question=research_question.strip(),
        created_by=principal.user_id,
    )
    session.add(project)
    record(
        session,
        ctx,
        action="research.project_created",
        organization_id=organization_id,
        resource_type="research_project",
        resource_id=project.id,
    )
    await session.commit()
    await session.refresh(project)
    return project


async def list_projects(
    session: AsyncSession, principal: Principal, *, organization_id: uuid.UUID | None
) -> Sequence[ResearchProject]:
    scope = principal.scope(Permission.GOLD_READ)
    if scope.is_empty:
        raise PermissionDeniedError("Missing permission: gold:read")
    stmt = select(ResearchProject).order_by(ResearchProject.created_at.desc()).limit(200)
    org_filter = scope.as_filter()
    if org_filter is not None:
        stmt = stmt.where(ResearchProject.organization_id.in_(org_filter))
    if organization_id is not None:
        stmt = stmt.where(ResearchProject.organization_id == organization_id)
    return (await session.scalars(stmt)).all()


async def get_project(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> tuple[ResearchProject, Sequence[ResearchAnalysis], Sequence[ExportRequest]]:
    project = await _project(session, principal, project_id)
    analyses = (
        await session.scalars(
            select(ResearchAnalysis)
            .where(ResearchAnalysis.project_id == project.id)
            .order_by(ResearchAnalysis.created_at)
        )
    ).all()
    exports = (
        await session.scalars(
            select(ExportRequest)
            .where(ExportRequest.project_id == project.id)
            .order_by(ExportRequest.created_at.desc())
        )
    ).all()
    return project, analyses, exports


# --------------------------------------------------------------------------- analyses


def _filters(project: ResearchProject, f: SpecFilters) -> Filters:
    return Filters(
        organization_id=project.organization_id,
        synthetic=project.is_synthetic,
        date_from=f.date_from,
        date_to=f.date_to,
        subject_id=f.subject_id,
        grade=f.grade,
        assessment_type=f.assessment_type,
        topic_id=f.topic_id,
    )


async def _labelled(engine: Analytics, dimension: str, key: str) -> str:
    kind = {"subject_id": LabelKind.SUBJECT, "topic_id": LabelKind.TOPIC}.get(dimension)
    if kind is None:
        return key
    try:
        return await engine._label(kind, uuid.UUID(key))
    except ValueError:
        return key


def _group(rows: list[dict[str, Any]], key: str) -> stats.GroupSums:
    row = next((r for r in rows if r["key"] == key), None)
    if row is None or not row["n"]:
        raise AppError(f"Group '{key}' has no non-suppressed data", code="empty_group")
    return stats.GroupSums(key, int(row["n"]), float(row["s"]), float(row["s2"]))


async def _compute(
    session: AsyncSession,
    clickhouse: Any,
    settings: Settings,
    project: ResearchProject,
    spec: AnalysisSpec,
    version: DatasetVersion | None,
) -> dict[str, Any]:
    if isinstance(spec, ModelEvaluation):
        model = await session.get(ModelVersion, spec.model_version_id)
        if (
            model is None
            or model.organization_id != project.organization_id
            or model.is_synthetic != project.is_synthetic
        ):
            raise NotFoundError("Model version not found")
        return {
            "task": model.task,
            "version": model.version,
            "algorithm": model.algorithm,
            "training_status": model.training_status,
            "approval_status": model.approval_status,
            "training_dataset_version_ids": model.training_dataset_version_ids,
            "metrics": model.metrics,
            "evaluation": model.evaluation,
            "parameters": model.parameters,
            "artifact_sha256": model.artifact_sha256,
        }
    if version is None:
        raise AppError("A gold version is required", code="no_approved_version")
    engine = Analytics(
        session,
        clickhouse,
        Scope(_filters(project, spec.filters), version, settings.gold_min_cell_size),
    )
    result: dict[str, Any]
    try:
        if isinstance(spec, GroupComparison):
            rows = await grouped_scores(engine, spec.dimension)
            a, b = _group(rows, spec.group_a), _group(rows, spec.group_b)
            result = {
                "test": "Welch two-sample t-test on normalized scores",
                "group_a": await _labelled(engine, spec.dimension, a.key),
                "group_b": await _labelled(engine, spec.dimension, b.key),
                **stats.welch_t_test(a, b),
            }
        elif isinstance(spec, Anova):
            rows = await grouped_scores(engine, spec.dimension)
            groups = [
                stats.GroupSums(r["key"], int(r["n"]), float(r["s"]), float(r["s2"]))
                for r in rows
                if r["n"]
            ]
            result = {
                "test": "One-way ANOVA on normalized scores",
                "dimension": spec.dimension,
                **stats.one_way_anova(groups),
                "group_means": [
                    {
                        "group": await _labelled(engine, spec.dimension, g.key),
                        "n": g.n,
                        "mean": round(g.mean, 6),
                    }
                    for g in groups
                ],
            }
        elif isinstance(spec, ProportionComparison):
            rows = await grouped_correct(engine, spec.dimension)
            pick = {r["key"]: r for r in rows}
            if spec.group_a not in pick or spec.group_b not in pick:
                raise AppError("A group has no non-suppressed data", code="empty_group")
            ra, rb = pick[spec.group_a], pick[spec.group_b]
            result = {
                "test": "Two-proportion z-test on correct answers",
                "group_a": await _labelled(engine, spec.dimension, spec.group_a),
                "group_b": await _labelled(engine, spec.dimension, spec.group_b),
                **stats.two_proportion_z_test(
                    int(ra["c"]), int(ra["n"]), int(rb["c"]), int(rb["n"])
                ),
            }
        elif isinstance(spec, TrendTest):
            rows = await grouped_scores(engine, "period")
            points = [
                (float(i), float(r["s"]) / int(r["n"]), int(r["n"]))
                for i, r in enumerate(rows)
                if r["n"]
            ]
            result = {
                "test": "Weighted linear trend of monthly mean score",
                **stats.weighted_trend(points),
                "first_period": rows[0]["key"] if rows else None,
                "last_period": rows[-1]["key"] if rows else None,
            }
        else:
            overview = await engine.overview()
            data = overview["data"]
            result = {
                "test": "Score distribution",
                "attempts": data["attempts"],
                "mean": data["average_score"],
                "sd": data["stddev"],
                "median_approx": data["median_score_approx"],
                "buckets": data["score_distribution"],
            }
    except ValueError as exc:
        raise AppError(str(exc), code="insufficient_data") from exc
    suppression = await engine._suppressed(
        "topic_cells" if isinstance(spec, ProportionComparison) else "performance_cells"
    )
    return {
        **result,
        "suppressed_cells_excluded": suppression["suppressed"],
        "ignored_filters": sorted(engine.ignored),
    }


async def add_analysis(
    session: AsyncSession,
    clickhouse: Any,
    settings: Settings,
    ctx: AuditContext,
    principal: Principal,
    *,
    project_id: uuid.UUID,
    title: str,
    spec_raw: dict[str, Any],
    dataset_version_id: uuid.UUID | None,
) -> ResearchAnalysis:
    project = await _project(session, principal, project_id)
    _require_write(principal, project.organization_id)
    spec = parse_spec(spec_raw)
    version = (
        None
        if isinstance(spec, ModelEvaluation)
        else await _gold_version(session, project, dataset_version_id)
    )
    result = await _compute(session, clickhouse, settings, project, spec, version)
    analysis = ResearchAnalysis(
        id=uuid.uuid4(),
        project_id=project.id,
        title=title.strip(),
        spec=spec.model_dump(mode="json"),
        dataset_version_id=version.id if version else None,
        model_version_id=spec.model_version_id if isinstance(spec, ModelEvaluation) else None,
        result=result,
        result_sha256=result_hash(result),
        code_version=settings.code_version,
        reruns=0,
        created_by=principal.user_id,
    )
    session.add(analysis)
    record(
        session,
        ctx,
        action="research.analysis_run",
        organization_id=project.organization_id,
        resource_type="research_analysis",
        resource_id=analysis.id,
        metadata={"type": spec.type},
    )
    await session.commit()
    return analysis


async def rerun_analysis(
    session: AsyncSession,
    clickhouse: Any,
    settings: Settings,
    principal: Principal,
    *,
    analysis_id: uuid.UUID,
) -> ResearchAnalysis:
    analysis = await session.get(ResearchAnalysis, analysis_id, with_for_update=True)
    if analysis is None:
        raise NotFoundError("Analysis not found")
    project = await _project(session, principal, analysis.project_id)
    spec = parse_spec(analysis.spec)
    version = (
        await session.get(DatasetVersion, analysis.dataset_version_id)
        if analysis.dataset_version_id
        else None
    )
    result = await _compute(session, clickhouse, settings, project, spec, version)
    analysis.reruns += 1
    analysis.last_rerun_at = datetime.now(UTC)
    analysis.reproduced = result_hash(result) == analysis.result_sha256
    await session.commit()
    return analysis


# --------------------------------------------------------------------------- report


def _md_value(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.4g}"
    if isinstance(value, list | dict):
        return f"`{json.dumps(value, default=str)[:300]}`"
    return str(value)


def _reproduced(value: bool | None) -> str:
    return "not re-run yet" if value is None else "yes" if value else "NO"


async def report_markdown(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> str:
    project, analyses, exports = await get_project(session, principal, project_id)
    lines = [
        f"# {project.title}",
        "",
        "> SYNTHETIC DATA - results do not describe real learners." if project.is_synthetic else "",
        "",
        f"**Research question.** {project.research_question}",
        "",
        f"Organization `{project.organization_id}` · created {project.created_at:%Y-%m-%d}",
        "",
        "All figures come from approved, small-cell-suppressed gold datasets or registered "
        "model versions. Each analysis is pinned to the exact version it used; re-running it "
        "must reproduce the same result hash.",
        "",
    ]
    for index, a in enumerate(analyses, start=1):
        version = (
            await session.get(DatasetVersion, a.dataset_version_id)
            if a.dataset_version_id
            else None
        )
        lines += [
            f"## {index}. {a.title}",
            "",
            f"- Specification: `{json.dumps(a.spec, sort_keys=True)}`",
            f"- Data: gold `{GOLD_DATASET}` v{version.version} (`{version.id}`), lineage "
            f"`{json.dumps(version.lineage, default=str)[:300]}`"
            if version
            else f"- Model version: `{a.model_version_id}`",
            f"- Code version: `{a.code_version}` · result SHA-256 `{a.result_sha256[:16]}…`",
            f"- Reproduced: {_reproduced(a.reproduced)} ({a.reruns} re-runs)",
            "",
            "| Statistic | Value |",
            "|---|---|",
            *[f"| {k} | {_md_value(v)} |" for k, v in a.result.items()],
            "",
        ]
    if exports:
        lines += [
            "## Data exports",
            "",
            "| Table | Format | Status | Requested |",
            "|---|---|---|---|",
        ]
        lines += [
            f"| {e.gold_table} | {e.file_format} | {e.status} | {e.created_at:%Y-%m-%d} |"
            for e in exports
        ]
    return "\n".join(line for line in lines if line is not None) + "\n"


# --------------------------------------------------------------------------- exports


async def request_export(
    session: AsyncSession,
    ctx: AuditContext,
    principal: Principal,
    *,
    project_id: uuid.UUID,
    gold_table: str,
    file_format: str,
    justification: str,
    dataset_version_id: uuid.UUID | None,
) -> ExportRequest:
    project = await _project(session, principal, project_id)
    _require_write(principal, project.organization_id)
    if gold_table not in GOLD_TABLES:
        raise AppError("Unknown gold table", code="invalid_table")
    version = await _gold_version(session, project, dataset_version_id)
    export = ExportRequest(
        id=uuid.uuid4(),
        project_id=project.id,
        organization_id=project.organization_id,
        dataset_version_id=version.id,
        gold_table=gold_table,
        file_format=file_format,
        justification=justification.strip(),
        status=ExportStatus.PENDING.value,
        requested_by=principal.user_id,
        downloads=0,
    )
    session.add(export)
    record(
        session,
        ctx,
        action="research.export_requested",
        organization_id=project.organization_id,
        resource_type="export_request",
        resource_id=export.id,
        metadata={"table": gold_table, "format": file_format},
    )
    await session.commit()
    return export


async def list_exports(
    session: AsyncSession, principal: Principal, *, status: ExportStatus | None
) -> Sequence[ExportRequest]:
    approve = principal.scope(Permission.DATASET_EXPORT_APPROVE)
    read = principal.scope(Permission.GOLD_READ)
    stmt = select(ExportRequest).order_by(ExportRequest.created_at.desc()).limit(200)
    if not approve.all_orgs:
        # Approvers see their organizations' queue; everyone else sees own requests.
        stmt = stmt.where(
            or_(
                ExportRequest.organization_id.in_(approve.org_ids),
                ExportRequest.requested_by == principal.user_id,
            )
        )
    if read.is_empty and approve.is_empty:
        raise PermissionDeniedError("Missing permission: gold:read")
    if status is not None:
        stmt = stmt.where(ExportRequest.status == status.value)
    return (await session.scalars(stmt)).all()


async def review_export(
    session: AsyncSession,
    ctx: AuditContext,
    principal: Principal,
    *,
    export_id: uuid.UUID,
    approve: bool,
    note: str | None,
) -> ExportRequest:
    export = await session.get(ExportRequest, export_id, with_for_update=True)
    if export is None or not principal.has(
        Permission.DATASET_EXPORT_APPROVE, export.organization_id
    ):
        raise NotFoundError("Export request not found")
    if export.status != ExportStatus.PENDING.value:
        raise ConflictError(f"Export request is {export.status}")
    if export.requested_by == principal.user_id:
        raise PermissionDeniedError("An export cannot be approved by its requester")
    now = datetime.now(UTC)
    export.status = (ExportStatus.APPROVED if approve else ExportStatus.REJECTED).value
    export.reviewed_by = principal.user_id
    export.reviewed_at = now
    export.review_note = (note or "").strip()[:500] or None
    export.expires_at = now + EXPORT_TTL if approve else None
    record(
        session,
        ctx,
        action="research.export_approved" if approve else "research.export_rejected",
        organization_id=export.organization_id,
        resource_type="export_request",
        resource_id=export.id,
    )
    await session.commit()
    return export


async def download_export(
    session: AsyncSession,
    clickhouse: Any,
    ctx: AuditContext,
    principal: Principal,
    *,
    export_id: uuid.UUID,
) -> tuple[bytes, str, str]:
    export = await session.get(ExportRequest, export_id, with_for_update=True)
    if export is None or export.requested_by != principal.user_id:
        raise NotFoundError("Export request not found")
    if not principal.has(Permission.GOLD_READ, export.organization_id):
        raise NotFoundError("Export request not found")
    if export.status != ExportStatus.APPROVED.value:
        raise ConflictError(f"Export request is {export.status}")
    if export.expires_at is None or export.expires_at < datetime.now(UTC):
        raise ConflictError("Export approval has expired; request it again")
    project = await session.get(ResearchProject, export.project_id)
    version = await session.get(DatasetVersion, export.dataset_version_id)
    if project is None or version is None:
        raise NotFoundError("Export request not found")
    result = await clickhouse.query(
        f"SELECT * EXCEPT (organization_id, built_at) FROM ei_gold.{export.gold_table} "
        "WHERE organization_id = {org:UUID} AND is_synthetic = {synthetic:Bool} "
        "AND dataset_version = {version:UInt32} AND NOT suppressed",
        parameters={
            "org": export.organization_id,
            "synthetic": project.is_synthetic,
            "version": version.version,
        },
    )
    columns = list(result.column_names)
    data: dict[str, list[Any]] = {c: [] for c in columns}
    for row in result.result_rows:
        for column, value in zip(columns, row, strict=True):
            data[column].append(str(value) if isinstance(value, uuid.UUID) else value)
    frame = pl.DataFrame(data, strict=False).drop("suppressed", strict=False)
    buffer = io.BytesIO()
    if export.file_format == "parquet":
        frame.write_parquet(buffer)
        media = "application/vnd.apache.parquet"
    else:
        if project.is_synthetic:
            buffer.write(b"# SYNTHETIC DATA - not real learners\n")
        frame.with_columns(
            [
                pl.col(c).list.eval(pl.element().cast(pl.Utf8)).list.join(";")
                for c, t in frame.schema.items()
                if isinstance(t, pl.List)
            ]
        ).write_csv(buffer)
        media = "text/csv; charset=utf-8"
    export.downloads += 1
    record(
        session,
        ctx,
        action="research.export_downloaded",
        organization_id=export.organization_id,
        resource_type="export_request",
        resource_id=export.id,
        metadata={"rows": frame.height, "table": export.gold_table},
    )
    await session.commit()
    marker = "synthetic-" if project.is_synthetic else ""
    name = f"eduintel-{marker}{export.gold_table}-v{version.version}.{export.file_format}"
    return buffer.getvalue(), media, name


# --------------------------------------------------------------------------- catalog & retention


async def pinned_gold_versions(session: AsyncSession, dataset_id: uuid.UUID) -> set[int]:
    """Gold versions referenced by analyses or live exports: never deleted from gold."""
    from_analyses = select(DatasetVersion.version).join(
        ResearchAnalysis, ResearchAnalysis.dataset_version_id == DatasetVersion.id
    )
    from_exports = (
        select(DatasetVersion.version)
        .join(ExportRequest, ExportRequest.dataset_version_id == DatasetVersion.id)
        .where(ExportRequest.status != ExportStatus.REJECTED.value)
    )
    versions: set[int] = set()
    for stmt in (from_analyses, from_exports):
        versions |= set(
            (await session.scalars(stmt.where(DatasetVersion.dataset_id == dataset_id))).all()
        )
    return versions


COLUMN_DICTIONARY: dict[str, list[tuple[str, str]]] = {
    "performance_cells": [
        ("subject_id, grade_level, assessment_type, period", "cell key (month)"),
        ("attempts", "assessment attempts in the cell"),
        ("score_sum, score_sq_sum", "sum and sum of squares of normalized scores (0-100)"),
        ("questions_total, unanswered_total", "questions presented / left unanswered"),
        ("score_buckets", "attempts per 10-point score band"),
    ],
    "assessment_cells": [
        ("assessment_id, subject_id, assessment_type, period", "cell key (month)"),
        ("attempts, score_sum, score_sq_sum", "as in performance_cells"),
        ("duration_sum", "sum of completion durations in seconds"),
    ],
    "topic_cells": [
        ("subject_id, topic_id, grade_level, assessment_type, period", "cell key (month)"),
        ("responses, correct, incorrect, unanswered", "answer counts"),
    ],
    "question_cells": [
        ("question_id, subject_id, topic_id, period", "cell key (month)"),
        ("responses, correct, incorrect, unanswered", "answer counts"),
        ("median_response_time_ms", "median response time"),
        ("discrimination_index", "item-total correlation (50+ responses)"),
    ],
}


async def catalog(
    session: AsyncSession, principal: Principal, *, organization_id: uuid.UUID, is_synthetic: bool
) -> dict[str, Any]:
    if not _can_read(principal, organization_id):
        raise NotFoundError("Organization not found")
    versions = (
        await session.scalars(
            select(DatasetVersion)
            .join(Dataset, Dataset.id == DatasetVersion.dataset_id)
            .where(
                Dataset.organization_id == organization_id,
                Dataset.name == GOLD_DATASET,
                Dataset.layer == Layer.GOLD.value,
                Dataset.is_synthetic == is_synthetic,
                DatasetVersion.privacy_status == PrivacyStatus.APPROVED.value,
            )
            .order_by(DatasetVersion.version.desc())
        )
    ).all()
    return {
        "dataset": GOLD_DATASET,
        "synthetic": is_synthetic,
        "description": "Approved, small-cell-suppressed assessment aggregates. "
        "Suppressed cells are excluded from analyses and exports.",
        "tables": {
            table: [{"columns": c, "meaning": m} for c, m in columns]
            for table, columns in COLUMN_DICTIONARY.items()
        },
        "approved_versions": [
            {
                "id": str(v.id),
                "version": v.version,
                "rows": v.row_count,
                "quality_score": float(v.quality_score),
                "approved_at": v.reviewed_at.isoformat() if v.reviewed_at else None,
                "lineage": v.lineage,
            }
            for v in versions
        ],
    }
