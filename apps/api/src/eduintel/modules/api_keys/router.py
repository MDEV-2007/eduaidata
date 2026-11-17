"""API key management for organization admins (dashboard, cookie auth)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from eduintel.api.deps import PrincipalDep, SessionDep, UserContextDep
from eduintel.modules.api_keys import service
from eduintel.modules.api_keys.models import SCOPES

router = APIRouter(prefix="/api-keys", tags=["api keys"])


class ApiKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    prefix: str
    scopes: list[str]
    is_synthetic: bool
    rate_limit_per_minute: int
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    rotated_from_id: uuid.UUID | None


class IssuedKeyOut(BaseModel):
    key: ApiKeyOut
    api_key: str = Field(description="Shown once. Store it in a secret manager.")


class ApiKeyCreate(BaseModel):
    organization_id: uuid.UUID
    name: str = Field(min_length=3, max_length=120)
    scopes: list[str] = Field(min_length=1, description=f"Subset of {', '.join(SCOPES)}")
    synthetic: bool = False
    rate_limit_per_minute: int = Field(default=60, ge=1, le=6000)
    expires_in_days: int | None = Field(default=365, ge=1, le=730)


class UsageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    day: date
    endpoint: str
    status_class: str
    requests: int
    total_latency_ms: int


@router.post("", response_model=IssuedKeyOut, status_code=status.HTTP_201_CREATED)
async def create_key(
    body: ApiKeyCreate, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> IssuedKeyOut:
    issued = await service.create_key(
        session,
        ctx,
        principal,
        organization_id=body.organization_id,
        name=body.name,
        scopes=body.scopes,
        is_synthetic=body.synthetic,
        rate_limit_per_minute=body.rate_limit_per_minute,
        expires_in_days=body.expires_in_days,
    )
    return IssuedKeyOut(key=ApiKeyOut.model_validate(issued.key), api_key=issued.plaintext)


@router.get("", response_model=list[ApiKeyOut])
async def list_keys(
    session: SessionDep, principal: PrincipalDep, organization_id: uuid.UUID | None = None
) -> list[ApiKeyOut]:
    keys = await service.list_keys(session, principal, organization_id=organization_id)
    return [ApiKeyOut.model_validate(k) for k in keys]


@router.post("/{key_id}/revoke", response_model=ApiKeyOut)
async def revoke(
    key_id: uuid.UUID, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> ApiKeyOut:
    return ApiKeyOut.model_validate(
        await service.revoke_key(session, ctx, principal, key_id=key_id)
    )


@router.post("/{key_id}/rotate", response_model=IssuedKeyOut)
async def rotate(
    key_id: uuid.UUID, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> IssuedKeyOut:
    issued = await service.rotate_key(session, ctx, principal, key_id=key_id)
    return IssuedKeyOut(key=ApiKeyOut.model_validate(issued.key), api_key=issued.plaintext)


@router.get("/{key_id}/usage", response_model=list[UsageOut])
async def key_usage(
    request: Request,
    key_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> list[UsageOut]:
    await request.app.state.usage_buffer.flush(request.app.state.db.sessionmaker)
    rows = await service.usage(session, principal, key_id=key_id, days=days)
    return [UsageOut.model_validate(r) for r in rows]
