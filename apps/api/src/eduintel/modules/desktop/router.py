"""Desktop app endpoints: system status, job history, event log and the sync scheduler.

Reads: platform administrators (same permission as the storage dashboard).
Scheduler changes and manual runs: super administrators, audited.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from eduintel.api.deps import JobQueueDep, PrincipalDep, SessionDep, SettingsDep, UserContextDep
from eduintel.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from eduintel.modules.audit.service import Outcome, record
from eduintel.modules.desktop import service
from eduintel.modules.identity.principal import Principal
from eduintel.modules.identity.rbac import Permission
from eduintel.modules.jobs import service as job_runs
from eduintel.modules.jobs.models import JobEvent, JobRun, RunStatus, RunTrigger, SchedulerState
from eduintel.modules.scheduler import service as scheduler

router = APIRouter(prefix="/desktop", tags=["desktop"])

Level = Literal["debug", "info", "warning", "error"]


def _require_admin(principal: Principal) -> None:
    if not principal.has(Permission.AUDIT_READ):
        raise PermissionDeniedError("Platform administrators only")


def _require_system(principal: Principal) -> None:
    if not principal.has(Permission.SYSTEM_MANAGE):
        raise PermissionDeniedError("Super administrators only")


def _kind(kind: str) -> str:
    if kind not in scheduler.KINDS:
        raise NotFoundError("Unknown scheduled job")
    return kind


class SyncBlockedError(AppError):
    status_code = 409
    code = "sync_blocked"


class SchedulerUpdate(BaseModel):
    enabled: bool | None = None
    paused: bool | None = None
    interval_hours: int | None = Field(default=None, ge=1, le=168)


@router.get("/status")
async def status(
    principal: PrincipalDep, session: SessionDep, settings: SettingsDep
) -> dict[str, Any]:
    _require_admin(principal)
    return await service.status(session, settings)


@router.get("/sync-states")
async def sync_states(principal: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    _require_admin(principal)
    return {"items": await service.sync_states(session)}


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


@router.get("/jobs/{run_id}")
async def job_detail(
    run_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> dict[str, Any]:
    """One run with its events (oldest first) and the step progress derived from them."""
    _require_admin(principal)
    run = await session.get(JobRun, run_id)
    if run is None:
        raise NotFoundError("Job run not found")
    newest = (
        await session.scalars(
            select(JobEvent)
            .where(JobEvent.run_id == run_id)
            .order_by(JobEvent.id.desc())
            .limit(service.RUN_EVENT_LIMIT)
        )
    ).all()
    events = list(reversed(newest))
    return {
        "run": service.run_dict(run),
        "progress": service.run_progress(run, events),
        "events": [service.event_dict(e) for e in events],
        "truncated": len(newest) == service.RUN_EVENT_LIMIT,
    }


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


async def _scheduler_view(session: SessionDep, settings: SettingsDep, kind: str) -> dict[str, Any]:
    state = await session.get(SchedulerState, kind)
    if state is None:  # not created until first changed or ticked; show the defaults
        state = SchedulerState(
            kind=kind,
            enabled=False,
            paused=False,
            interval_hours=scheduler.DEFAULT_INTERVAL_HOURS,
            consecutive_failures=0,
        )
    gate = await scheduler.evaluate_gate(session, settings)
    return {**scheduler.state_dict(state), "gate": gate.as_dict()}


@router.get("/scheduler")
async def scheduler_list(
    principal: PrincipalDep, session: SessionDep, settings: SettingsDep
) -> dict[str, Any]:
    _require_admin(principal)
    return {"items": [await _scheduler_view(session, settings, k) for k in scheduler.KINDS]}


@router.patch("/scheduler/{kind}")
async def scheduler_update(
    kind: str,
    body: SchedulerUpdate,
    principal: PrincipalDep,
    session: SessionDep,
    settings: SettingsDep,
    ctx: UserContextDep,
) -> dict[str, Any]:
    _require_system(principal)
    _kind(kind)
    changes = body.model_dump(exclude_none=True)
    await scheduler.update_settings(session, kind, actor=principal.user_id, **changes)
    record(
        session,
        ctx,
        action="scheduler.updated",
        resource_type="scheduler",
        resource_id=kind,
        metadata=changes,
    )
    await session.commit()
    return await _scheduler_view(session, settings, kind)


@router.post("/scheduler/{kind}/run", status_code=202)
async def scheduler_run(
    kind: str,
    request: Request,
    principal: PrincipalDep,
    session: SessionDep,
    settings: SettingsDep,
    queue: JobQueueDep,
    ctx: UserContextDep,
) -> dict[str, Any]:
    """Queue a manual run. The approval gate applies exactly as for scheduled runs."""
    _require_system(principal)
    _kind(kind)
    sessionmaker = request.app.state.db.sessionmaker
    gate = await scheduler.evaluate_gate(session, settings)
    if not gate.allowed:
        run_id = await scheduler.record_blocked(
            sessionmaker, kind, RunTrigger.MANUAL, gate, requested_by=principal.user_id
        )
        record(
            session,
            ctx,
            action="scheduler.run_requested",
            outcome=Outcome.DENIED,
            resource_type="scheduler",
            resource_id=kind,
            metadata={"run_id": str(run_id), "reasons": gate.reasons},
        )
        await session.commit()
        raise SyncBlockedError("Synchronization is blocked: " + ", ".join(gate.reasons))
    # 409 job_already_running if a run of this kind is queued or running.
    run_id = await job_runs.queue_run(
        sessionmaker, kind, RunTrigger.MANUAL, requested_by=principal.user_id
    )
    try:
        await queue.enqueue_scheduled(run_id)
    except Exception as exc:
        await job_runs.finish_run(
            sessionmaker, run_id, RunStatus.FAILED, error="job queue unavailable"
        )
        raise ConflictError("Job queue unavailable; the run was not started") from exc
    record(
        session,
        ctx,
        action="scheduler.run_requested",
        resource_type="scheduler",
        resource_id=kind,
        metadata={"run_id": str(run_id)},
    )
    await session.commit()
    return {"run_id": str(run_id), "status": RunStatus.QUEUED.value}
