"""Desktop app endpoints: system status, job history and event log. Read-only.

Platform administrators only (same permission as the storage dashboard).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from sqlalchemy import select

from eduintel.api.deps import PrincipalDep, SessionDep, SettingsDep
from eduintel.core.errors import PermissionDeniedError
from eduintel.modules.desktop import service
from eduintel.modules.identity.principal import Principal
from eduintel.modules.identity.rbac import Permission
from eduintel.modules.jobs.models import JobEvent, JobRun, RunStatus

router = APIRouter(prefix="/desktop", tags=["desktop"])

Level = Literal["debug", "info", "warning", "error"]


def _require_admin(principal: Principal) -> None:
    if not principal.has(Permission.AUDIT_READ):
        raise PermissionDeniedError("Platform administrators only")


@router.get("/status")
async def status(
    principal: PrincipalDep, session: SessionDep, settings: SettingsDep
) -> dict[str, Any]:
    _require_admin(principal)
    return await service.status(session, settings)


@router.get("/jobs")
async def jobs(
    principal: PrincipalDep,
    session: SessionDep,
    kind: Annotated[str | None, Query(max_length=60)] = None,
    status: RunStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    _require_admin(principal)
    stmt = select(JobRun).order_by(JobRun.created_at.desc()).limit(limit)
    if kind:
        stmt = stmt.where(JobRun.kind == kind)
    if status:
        stmt = stmt.where(JobRun.status == status.value)
    runs = (await session.scalars(stmt)).all()
    return {"items": [service.run_dict(r) for r in runs]}


@router.get("/events")
async def events(
    principal: PrincipalDep,
    session: SessionDep,
    level: Level | None = None,
    component: Annotated[str | None, Query(max_length=40)] = None,
    run_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=80)] = None,
    before_id: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    _require_admin(principal)
    stmt = select(JobEvent).order_by(JobEvent.id.desc()).limit(limit)
    if level:
        stmt = stmt.where(JobEvent.level == level)
    if component:
        stmt = stmt.where(JobEvent.component == component)
    if run_id:
        stmt = stmt.where(JobEvent.run_id == run_id)
    if q:
        pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(JobEvent.event.ilike(pattern, escape="\\"))
    if before_id:
        stmt = stmt.where(JobEvent.id < before_id)
    rows = (await session.scalars(stmt)).all()
    return {
        "items": [service.event_dict(e) for e in rows],
        "next_before_id": rows[-1].id if len(rows) == limit else None,
    }
