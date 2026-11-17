from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from eduintel.api.deps import PrincipalDep, SessionDep
from eduintel.core.errors import NotFoundError, PermissionDeniedError
from eduintel.modules.audit import service
from eduintel.modules.identity.rbac import Permission

router = APIRouter(prefix="/audit-logs", tags=["audit"])


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int
    occurred_at: datetime
    actor_type: str
    actor_id: uuid.UUID | None
    organization_id: uuid.UUID | None
    action: str
    resource_type: str | None
    resource_id: str | None
    outcome: str
    request_id: str | None
    metadata: dict[str, Any] = Field(validation_alias="metadata_")


class AuditPage(BaseModel):
    items: list[AuditLogOut]
    next_before_id: int | None


@router.get("", response_model=AuditPage)
async def list_audit_logs(
    session: SessionDep,
    principal: PrincipalDep,
    organization_id: uuid.UUID | None = None,
    before_id: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> AuditPage:
    scope = principal.scope(Permission.AUDIT_READ)
    if scope.is_empty:
        raise PermissionDeniedError("Missing permission: audit:read")
    if organization_id is not None and not scope.contains(organization_id):
        raise NotFoundError("Organization not found")
    rows = await service.list_entries(
        session,
        organization_ids=scope.as_filter(),
        organization_id=organization_id,
        before_id=before_id,
        limit=limit,
    )
    items = [AuditLogOut.model_validate(r) for r in rows]
    next_before = items[-1].id if len(items) == limit else None
    return AuditPage(items=items, next_before_id=next_before)
