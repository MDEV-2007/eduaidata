from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field

from eduintel.api.deps import PrincipalDep, SessionDep, UserContextDep
from eduintel.modules.data_sources import service
from eduintel.modules.data_sources.models import IntegrationMethod, LabelKind, SourceType

router = APIRouter(tags=["data sources"])


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    slug: str
    source_type: SourceType
    integration_method: IntegrationMethod
    is_synthetic: bool
    is_active: bool
    retention_policy: str
    data_quality_status: str
    last_successful_sync_at: datetime | None
    last_failed_sync_at: datetime | None
    created_at: datetime


class SourceCreate(BaseModel):
    organization_id: uuid.UUID
    name: str = Field(min_length=2, max_length=200)
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    source_type: SourceType
    integration_method: IntegrationMethod = IntegrationMethod.FILE_UPLOAD
    retention_policy: str = Field(default="silver_24m", pattern=r"^[a-z0-9_]{2,40}$")


class ContractOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source_id: uuid.UUID
    dataset: str
    version: str
    status: str
    spec: dict[str, Any]
    spec_sha256: str
    created_by: uuid.UUID | None
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    created_at: datetime


class ContractCreate(BaseModel):
    document: str = Field(min_length=10, max_length=200_000, description="Contract YAML")


@router.get("/sources", response_model=list[SourceOut])
async def list_sources(
    session: SessionDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[SourceOut]:
    sources = await service.list_sources(session, principal, limit=limit, offset=offset)
    return [SourceOut.model_validate(s) for s in sources]


@router.post("/sources", response_model=SourceOut, status_code=status.HTTP_201_CREATED)
async def create_source(
    body: SourceCreate, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> SourceOut:
    source = await service.create_source(
        session,
        ctx,
        principal,
        organization_id=body.organization_id,
        name=body.name,
        slug=body.slug,
        source_type=body.source_type,
        integration_method=body.integration_method,
        retention_policy=body.retention_policy,
    )
    return SourceOut.model_validate(source)


@router.get("/sources/{source_id}", response_model=SourceOut)
async def get_source(
    source_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> SourceOut:
    return SourceOut.model_validate(await service.get_source(session, principal, source_id))


@router.get("/sources/{source_id}/contracts", response_model=list[ContractOut])
async def list_contracts(
    source_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> list[ContractOut]:
    contracts = await service.list_contracts(session, principal, source_id=source_id)
    return [ContractOut.model_validate(c) for c in contracts]


@router.post(
    "/sources/{source_id}/contracts",
    response_model=ContractOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_contract(
    source_id: uuid.UUID,
    body: ContractCreate,
    session: SessionDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
) -> ContractOut:
    contract = await service.create_contract(
        session, ctx, principal, source_id=source_id, document=body.document
    )
    return ContractOut.model_validate(contract)


@router.post("/contracts/{contract_id}/approve", response_model=ContractOut)
async def approve_contract(
    contract_id: uuid.UUID, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> ContractOut:
    contract = await service.approve_contract(session, ctx, principal, contract_id=contract_id)
    return ContractOut.model_validate(contract)


@router.post("/contracts/{contract_id}/deprecate", response_model=ContractOut)
async def deprecate_contract(
    contract_id: uuid.UUID, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> ContractOut:
    contract = await service.deprecate_contract(session, ctx, principal, contract_id=contract_id)
    return ContractOut.model_validate(contract)


class LabelItem(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    label: str = Field(min_length=1, max_length=200)


class LabelsUpdate(BaseModel):
    kind: LabelKind
    items: list[LabelItem] = Field(max_length=5000)


class LabelsResult(BaseModel):
    updated: int


@router.put("/sources/{source_id}/labels", response_model=LabelsResult)
async def set_labels(
    source_id: uuid.UUID,
    body: LabelsUpdate,
    session: SessionDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
) -> LabelsResult:
    """Names for subjects/topics/assessments/questions, keyed by the same source keys the
    contract hashes with ``uuid5``. Labels are public reference data, never learner data."""
    updated = await service.set_labels(
        session,
        ctx,
        principal,
        source_id=source_id,
        kind=body.kind,
        items=[(i.key, i.label) for i in body.items],
    )
    return LabelsResult(updated=updated)
