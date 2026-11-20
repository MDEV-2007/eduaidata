from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from eduintel.api.deps import PrincipalDep, SessionDep, UserContextDep
from eduintel.modules.datasets import service

router = APIRouter(prefix="/datasets", tags=["datasets"])


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version: int
    is_current: bool
    row_count: int
    quality_score: Decimal
    privacy_status: str
    retention_policy: str
    lineage: dict[str, Any]
    created_at: datetime
    reviewed_by: uuid.UUID | None
    reviewed_at: datetime | None


class DatasetOut(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    layer: str
    is_synthetic: bool
    schema_version: str
    current_version: VersionOut | None


@router.get("", response_model=list[DatasetOut])
async def list_datasets(
    session: SessionDep, principal: PrincipalDep, organization_id: uuid.UUID | None = None
) -> list[DatasetOut]:
    views = await service.list_datasets(session, principal, organization_id=organization_id)
    return [
        DatasetOut(
            id=v.dataset.id,
            organization_id=v.dataset.organization_id,
            name=v.dataset.name,
            layer=v.dataset.layer,
            is_synthetic=v.dataset.is_synthetic,
            schema_version=v.dataset.schema_version,
            current_version=VersionOut.model_validate(v.current) if v.current else None,
        )
        for v in views
    ]


@router.get("/{dataset_id}/versions", response_model=list[VersionOut])
async def list_versions(
    dataset_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> list[VersionOut]:
    versions = await service.list_versions(session, principal, dataset_id)
    return [VersionOut.model_validate(v) for v in versions]


@router.get("/versions/{version_id}/review")
async def version_review(
    version_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> dict[str, Any]:
    """Counts, quality, contract, suppression and two-person status for the reviewer."""
    return await service.review_summary(session, principal, version_id=version_id)


@router.post("/versions/{version_id}/approve", response_model=VersionOut)
async def approve_version(
    version_id: uuid.UUID, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> VersionOut:
    version = await service.review_version(
        session, ctx, principal, version_id=version_id, approve=True
    )
    return VersionOut.model_validate(version)


@router.post("/versions/{version_id}/reject", response_model=VersionOut)
async def reject_version(
    version_id: uuid.UUID, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> VersionOut:
    version = await service.review_version(
        session, ctx, principal, version_id=version_id, approve=False
    )
    return VersionOut.model_validate(version)
