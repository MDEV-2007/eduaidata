from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict

from eduintel.api.deps import (
    JobQueueDep,
    ObjectStoreDep,
    PrincipalDep,
    SessionDep,
    SettingsDep,
    UserContextDep,
)
from eduintel.modules.ingestion import service
from eduintel.modules.ingestion.models import JobStatus

router = APIRouter(tags=["ingestion"])


class ImportJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    source_id: uuid.UUID
    contract_id: uuid.UUID
    dataset: str
    status: JobStatus
    is_synthetic: bool
    file_format: str
    file_sha256: str
    file_size_bytes: int
    declared_record_count: int
    total_rows: int | None
    accepted_rows: int | None
    rejected_rows: int | None
    error_code: str | None
    error_message: str | None
    report: dict[str, Any]
    attempts: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class IntakeOut(BaseModel):
    job: ImportJobOut
    deduplicated: bool


@router.post(
    "/sources/{source_id}/imports",
    response_model=IntakeOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload(
    source_id: uuid.UUID,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    store: ObjectStoreDep,
    queue: JobQueueDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
    file: Annotated[UploadFile, File(description="CSV or JSONL payload")],
    dataset: Annotated[str, Form(max_length=60)],
    contract_version: Annotated[str, Form(pattern=r"^\d+\.\d+\.\d+$")],
    record_count: Annotated[int, Form(ge=0)],
    sha256: Annotated[str, Form(pattern=r"^[A-Fa-f0-9]{64}$")],
    is_synthetic: Annotated[bool, Form()],
) -> IntakeOut:
    result = await service.create_import(
        session,
        settings,
        store,
        queue,
        ctx,
        principal,
        source_id=source_id,
        manifest=service.UploadManifest(
            dataset=dataset,
            contract_version=contract_version,
            record_count=record_count,
            sha256=sha256,
            is_synthetic=is_synthetic,
        ),
        filename=file.filename or "",
        stream=file.file,
    )
    if result.deduplicated:
        response.status_code = status.HTTP_200_OK
    return IntakeOut(job=ImportJobOut.model_validate(result.job), deduplicated=result.deduplicated)


@router.get("/imports", response_model=list[ImportJobOut])
async def list_jobs(
    session: SessionDep,
    principal: PrincipalDep,
    source_id: uuid.UUID | None = None,
    job_status: Annotated[JobStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ImportJobOut]:
    jobs = await service.list_jobs(
        session, principal, source_id=source_id, status=job_status, limit=limit, offset=offset
    )
    return [ImportJobOut.model_validate(j) for j in jobs]


@router.get("/imports/{job_id}", response_model=ImportJobOut)
async def get_job(job_id: uuid.UUID, session: SessionDep, principal: PrincipalDep) -> ImportJobOut:
    return ImportJobOut.model_validate(await service.get_job(session, principal, job_id))


@router.post("/imports/{job_id}/cancel", response_model=ImportJobOut)
async def cancel_job(
    job_id: uuid.UUID, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> ImportJobOut:
    return ImportJobOut.model_validate(await service.cancel_job(session, ctx, principal, job_id))


@router.post("/imports/{job_id}/retry", response_model=ImportJobOut)
async def retry_job(
    job_id: uuid.UUID,
    session: SessionDep,
    queue: JobQueueDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
) -> ImportJobOut:
    job = await service.retry_job(session, queue, ctx, principal, job_id)
    return ImportJobOut.model_validate(job)
