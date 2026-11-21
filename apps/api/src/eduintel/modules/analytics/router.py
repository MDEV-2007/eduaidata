from __future__ import annotations

import asyncio
import csv
import io
import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from eduintel.api.deps import PrincipalDep, SessionDep, SettingsDep, UserContextDep
from eduintel.core.errors import AppError
from eduintel.modules.analytics.service import Analytics, Filters, Granularity, open_scope
from eduintel.modules.analytics.service import data_status as analytics_data_status
from eduintel.modules.audit.service import record
from eduintel.modules.warehouse.gold import get_async_client

router = APIRouter(prefix="/analytics", tags=["analytics"])

ExportView = Literal["subjects", "topics", "questions", "assessments", "trends"]


_clickhouse_lock = asyncio.Lock()


async def get_clickhouse(request: Request, settings: SettingsDep) -> Any:
    client = getattr(request.app.state, "clickhouse", None)
    if client is None:
        # One shared client per app: concurrent first requests must not each open one
        # (only the last would be stored and closed at shutdown).
        async with _clickhouse_lock:
            client = getattr(request.app.state, "clickhouse", None)
            if client is None:
                client = await get_async_client(settings)
                request.app.state.clickhouse = client
    return client


ClickHouseDep = Annotated[Any, Depends(get_clickhouse)]


def get_filters(
    organization_id: uuid.UUID,
    synthetic: bool = False,
    date_from: date | None = None,
    date_to: date | None = None,
    subject_id: uuid.UUID | None = None,
    grade: Annotated[int | None, Query(ge=0, le=12)] = None,
    assessment_type: Annotated[str | None, Query(max_length=20)] = None,
    topic_id: uuid.UUID | None = None,
) -> Filters:
    if date_from and date_to and date_from > date_to:
        raise AppError("date_from must not be after date_to", code="invalid_range")
    return Filters(
        organization_id=organization_id,
        synthetic=synthetic,
        date_from=date_from,
        date_to=date_to,
        subject_id=subject_id,
        grade=grade,
        assessment_type=assessment_type,
        topic_id=topic_id,
    )


FiltersDep = Annotated[Filters, Depends(get_filters)]


def _unpublished(filters: Filters) -> dict[str, Any]:
    return {
        "organization_id": str(filters.organization_id),
        "synthetic": filters.synthetic,
        "dataset_version": None,
        "data": None,
        "message": "No approved analytics version yet. Approve a gold version in Datasets.",
    }


async def _engine(
    session: SessionDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    clickhouse: ClickHouseDep,
    filters: FiltersDep,
) -> Analytics | Filters:
    scope = await open_scope(session, principal, filters, settings.gold_min_cell_size)
    if scope is None:
        return filters
    return Analytics(session, clickhouse, scope)


EngineDep = Annotated[Analytics | Filters, Depends(_engine)]


@router.get("/filters")
async def filter_options(engine: EngineDep) -> dict[str, Any]:
    return await engine.filter_options() if isinstance(engine, Analytics) else _unpublished(engine)


@router.get("/activity")
async def activity(engine: EngineDep) -> dict[str, Any]:
    """Distinct active learners per month and in total (counts only, k-suppressed)."""
    return await engine.activity() if isinstance(engine, Analytics) else _unpublished(engine)


@router.get("/data-status")
async def data_status(
    session: SessionDep,
    principal: PrincipalDep,
    clickhouse: ClickHouseDep,
    filters: FiltersDep,
) -> dict[str, Any]:
    """Freshness, import counts, rejected rows and suppressed cells; works before approval."""
    return await analytics_data_status(session, principal, clickhouse, filters)


@router.get("/overview")
async def overview(engine: EngineDep) -> dict[str, Any]:
    return await engine.overview() if isinstance(engine, Analytics) else _unpublished(engine)


@router.get("/trends")
async def trends(engine: EngineDep, granularity: Granularity = "month") -> dict[str, Any]:
    if not isinstance(engine, Analytics):
        return _unpublished(engine)
    return await engine.trends(granularity)


@router.get("/subjects")
async def subjects(engine: EngineDep) -> dict[str, Any]:
    return await engine.subjects() if isinstance(engine, Analytics) else _unpublished(engine)


@router.get("/subjects/{subject_id}")
async def subject_detail(subject_id: uuid.UUID, engine: EngineDep) -> dict[str, Any]:
    if not isinstance(engine, Analytics):
        return _unpublished(engine)
    return await engine.subject_detail(subject_id)


@router.get("/topics")
async def topics(engine: EngineDep) -> dict[str, Any]:
    return await engine.topics() if isinstance(engine, Analytics) else _unpublished(engine)


@router.get("/questions")
async def questions(
    engine: EngineDep,
    order: Literal["hardest", "easiest", "discrimination"] = "hardest",
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> dict[str, Any]:
    if not isinstance(engine, Analytics):
        return _unpublished(engine)
    return await engine.questions(limit=limit, order=order)


@router.get("/assessments")
async def assessments(engine: EngineDep) -> dict[str, Any]:
    return await engine.assessments() if isinstance(engine, Analytics) else _unpublished(engine)


def _cell(value: Any) -> Any:
    if isinstance(value, list):
        value = ";".join(str(v) for v in value if not isinstance(v, dict))
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value  # spreadsheet formula injection guard
    return value


def to_csv(rows: list[dict[str, Any]]) -> str:
    flat = [{k: _cell(v) for k, v in row.items() if not _is_nested(v)} for row in rows]
    columns: list[str] = []
    for row in flat:
        columns.extend(c for c in row if c not in columns)
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(flat)
    return out.getvalue()


def _is_nested(value: Any) -> bool:
    return isinstance(value, dict) or (
        isinstance(value, list) and any(isinstance(v, dict) for v in value)
    )


@router.get("/export.csv")
async def export_csv(
    engine: EngineDep,
    session: SessionDep,
    ctx: UserContextDep,
    view: ExportView,
    granularity: Granularity = "month",
) -> Response:
    """Approved, suppressed aggregates only. Every export is audited."""
    if not isinstance(engine, Analytics):
        raise AppError("No approved analytics version yet", code="no_published_version")
    result = {
        "subjects": engine.subjects,
        "topics": engine.topics,
        "questions": engine.questions,
        "assessments": engine.assessments,
    }.get(view)
    payload = await result() if result else await engine.trends(granularity)
    rows = payload["data"]["points"] if view == "trends" else payload["data"]
    filters = engine.scope.filters
    record(
        session,
        ctx,
        action="analytics.exported",
        organization_id=filters.organization_id,
        resource_type="dataset_version",
        resource_id=engine.scope.version.id,
        metadata={"view": view, "rows": len(rows), "synthetic": filters.synthetic},
    )
    await session.commit()
    marker = "synthetic-" if filters.synthetic else ""
    name = f"eduintel-{marker}{view}-v{engine.scope.version.version}.csv"
    header = "# SYNTHETIC DATA - not real learners\n" if filters.synthetic else ""
    return Response(
        header + to_csv(rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
