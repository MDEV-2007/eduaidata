from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field

from eduintel.api.deps import PrincipalDep, SessionDep, UserContextDep
from eduintel.modules.organizations import service

router = APIRouter(prefix="/organizations", tags=["organizations"])


class OrganizationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    is_active: bool
    created_at: datetime


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")


class OrganizationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    is_active: bool | None = None


@router.get("", response_model=list[OrganizationOut])
async def list_organizations(
    session: SessionDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[OrganizationOut]:
    orgs = await service.list_organizations(session, principal, limit=limit, offset=offset)
    return [OrganizationOut.model_validate(o) for o in orgs]


@router.post("", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED)
async def create_organization(
    body: OrganizationCreate, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> OrganizationOut:
    org = await service.create_organization(session, ctx, principal, name=body.name, slug=body.slug)
    return OrganizationOut.model_validate(org)


@router.get("/{organization_id}", response_model=OrganizationOut)
async def get_organization(
    organization_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> OrganizationOut:
    return OrganizationOut.model_validate(
        await service.get_organization(session, principal, organization_id)
    )


@router.patch("/{organization_id}", response_model=OrganizationOut)
async def update_organization(
    organization_id: uuid.UUID,
    body: OrganizationUpdate,
    session: SessionDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
) -> OrganizationOut:
    org = await service.update_organization(
        session, ctx, principal, organization_id, name=body.name, is_active=body.is_active
    )
    return OrganizationOut.model_validate(org)
