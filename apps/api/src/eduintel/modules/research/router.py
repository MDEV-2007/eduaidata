from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from eduintel.api.deps import PrincipalDep, SessionDep, SettingsDep, UserContextDep
from eduintel.modules.analytics.router import ClickHouseDep
from eduintel.modules.research import service
from eduintel.modules.research.models import ExportStatus

router = APIRouter(prefix="/research", tags=["research"])


class ProjectCreate(BaseModel):
    organization_id: uuid.UUID
    synthetic: bool = False
    title: str = Field(min_length=3, max_length=200)
    research_question: str = Field(min_length=10, max_length=5000)


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    is_synthetic: bool
    title: str
    research_question: str
    created_by: uuid.UUID | None
    created_at: datetime


class AnalysisCreate(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    spec: dict[str, Any]
    dataset_version_id: uuid.UUID | None = None


class AnalysisOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())

    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    spec: dict[str, Any]
    dataset_version_id: uuid.UUID | None
    model_version_id: uuid.UUID | None
    result: dict[str, Any]
    result_sha256: str
    code_version: str
    reruns: int
    last_rerun_at: datetime | None
    reproduced: bool | None
    created_at: datetime


class ExportCreate(BaseModel):
    gold_table: Literal["performance_cells", "assessment_cells", "topic_cells", "question_cells"]
    file_format: Literal["csv", "parquet"] = "csv"
    justification: str = Field(min_length=20, max_length=2000)
    dataset_version_id: uuid.UUID | None = None


class ExportReview(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class ExportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    organization_id: uuid.UUID
    dataset_version_id: uuid.UUID
    gold_table: str
    file_format: str
    justification: str
    status: ExportStatus
    requested_by: uuid.UUID | None
    reviewed_by: uuid.UUID | None
    review_note: str | None
    downloads: int
    created_at: datetime
    reviewed_at: datetime | None
    expires_at: datetime | None


class ProjectDetail(BaseModel):
    project: ProjectOut
    analyses: list[AnalysisOut]
    exports: list[ExportOut]


@router.get("/catalog")
async def catalog(
    organization_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    synthetic: bool = False,
) -> dict[str, Any]:
    return await service.catalog(
        session, principal, organization_id=organization_id, is_synthetic=synthetic
    )


@router.post("/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(
    body: ProjectCreate, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> ProjectOut:
    project = await service.create_project(
        session,
        ctx,
        principal,
        organization_id=body.organization_id,
        is_synthetic=body.synthetic,
        title=body.title,
        research_question=body.research_question,
    )
    return ProjectOut.model_validate(project)


@router.get("/projects", response_model=list[ProjectOut])
async def list_projects(
    session: SessionDep, principal: PrincipalDep, organization_id: uuid.UUID | None = None
) -> list[ProjectOut]:
    projects = await service.list_projects(session, principal, organization_id=organization_id)
    return [ProjectOut.model_validate(p) for p in projects]


@router.get("/projects/{project_id}", response_model=ProjectDetail)
async def get_project(
    project_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> ProjectDetail:
    project, analyses, exports = await service.get_project(session, principal, project_id)
    return ProjectDetail(
        project=ProjectOut.model_validate(project),
        analyses=[AnalysisOut.model_validate(a) for a in analyses],
        exports=[ExportOut.model_validate(e) for e in exports],
    )


@router.post(
    "/projects/{project_id}/analyses",
    response_model=AnalysisOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_analysis(
    project_id: uuid.UUID,
    body: AnalysisCreate,
    session: SessionDep,
    clickhouse: ClickHouseDep,
    settings: SettingsDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
) -> AnalysisOut:
    analysis = await service.add_analysis(
        session,
        clickhouse,
        settings,
        ctx,
        principal,
        project_id=project_id,
        title=body.title,
        spec_raw=body.spec,
        dataset_version_id=body.dataset_version_id,
    )
    return AnalysisOut.model_validate(analysis)


@router.post("/analyses/{analysis_id}/rerun", response_model=AnalysisOut)
async def rerun(
    analysis_id: uuid.UUID,
    session: SessionDep,
    clickhouse: ClickHouseDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> AnalysisOut:
    analysis = await service.rerun_analysis(
        session, clickhouse, settings, principal, analysis_id=analysis_id
    )
    return AnalysisOut.model_validate(analysis)


@router.get("/projects/{project_id}/report.md")
async def report(project_id: uuid.UUID, session: SessionDep, principal: PrincipalDep) -> Response:
    text = await service.report_markdown(session, principal, project_id)
    return Response(
        text,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="research-{project_id}.md"'},
    )


@router.post(
    "/projects/{project_id}/exports",
    response_model=ExportOut,
    status_code=status.HTTP_201_CREATED,
)
async def request_export(
    project_id: uuid.UUID,
    body: ExportCreate,
    session: SessionDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
) -> ExportOut:
    export = await service.request_export(
        session,
        ctx,
        principal,
        project_id=project_id,
        gold_table=body.gold_table,
        file_format=body.file_format,
        justification=body.justification,
        dataset_version_id=body.dataset_version_id,
    )
    return ExportOut.model_validate(export)


@router.get("/exports", response_model=list[ExportOut])
async def list_exports(
    session: SessionDep, principal: PrincipalDep, export_status: ExportStatus | None = None
) -> list[ExportOut]:
    exports = await service.list_exports(session, principal, status=export_status)
    return [ExportOut.model_validate(e) for e in exports]


@router.post("/exports/{export_id}/approve", response_model=ExportOut)
async def approve_export(
    export_id: uuid.UUID,
    body: ExportReview,
    session: SessionDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
) -> ExportOut:
    export = await service.review_export(
        session, ctx, principal, export_id=export_id, approve=True, note=body.note
    )
    return ExportOut.model_validate(export)


@router.post("/exports/{export_id}/reject", response_model=ExportOut)
async def reject_export(
    export_id: uuid.UUID,
    body: ExportReview,
    session: SessionDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
) -> ExportOut:
    export = await service.review_export(
        session, ctx, principal, export_id=export_id, approve=False, note=body.note
    )
    return ExportOut.model_validate(export)


@router.get("/exports/{export_id}/download")
async def download_export(
    export_id: uuid.UUID,
    session: SessionDep,
    clickhouse: ClickHouseDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
) -> Response:
    content, media, name = await service.download_export(
        session, clickhouse, ctx, principal, export_id=export_id
    )
    return Response(
        content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'}
    )
