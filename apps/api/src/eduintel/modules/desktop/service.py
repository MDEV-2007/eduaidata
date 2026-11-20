"""Read-only system status for the desktop app (docs/DESKTOP_ARCHITECTURE.md §9).

Every value comes from a live check or a stored record; nothing is estimated. Secrets and
URLs are never returned, only whether something is configured.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi.concurrency import run_in_threadpool
from redis.asyncio import Redis
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.core.config import Settings
from eduintel.modules.data_sources.models import ContractStatus, DataContract, DataSource
from eduintel.modules.jobs.models import (
    ACTIVE_STATUSES,
    JobEvent,
    JobRun,
    RunStatus,
    WorkerHeartbeat,
)
from eduintel.modules.jobs.service import EVENT_RETENTION
from eduintel.modules.ml.models import ModelVersion
from eduintel.modules.operations.router import read_backup_snapshot
from eduintel.modules.sync.models import SyncState
from eduintel.modules.warehouse import clickhouse

WORKER_ALIVE_WITHIN = timedelta(minutes=3)  # worker beats every minute
CHECK_TIMEOUT_SECONDS = 3.0


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def _postgres(session: AsyncSession) -> dict[str, Any]:
    try:
        size = await session.scalar(text("SELECT pg_database_size(current_database())"))
        return {"healthy": True, "bytes": int(size or 0)}
    except Exception:
        await session.rollback()
        return {"healthy": False, "bytes": None}


async def _clickhouse(settings: Settings) -> dict[str, Any]:
    try:
        ok = await asyncio.wait_for(
            run_in_threadpool(clickhouse.ping, settings), CHECK_TIMEOUT_SECONDS
        )
    except TimeoutError:
        ok = False
    return {"healthy": bool(ok)}


async def _redis(settings: Settings) -> dict[str, Any]:
    client = Redis.from_url(
        settings.redis_url.get_secret_value(),
        socket_connect_timeout=CHECK_TIMEOUT_SECONDS,
        socket_timeout=CHECK_TIMEOUT_SECONDS,
    )
    try:
        return {"healthy": bool(await client.ping())}
    except Exception:
        return {"healthy": False}
    finally:
        await client.aclose()


async def _worker(session: AsyncSession, now: datetime) -> dict[str, Any]:
    beat = (
        await session.scalars(
            select(WorkerHeartbeat).order_by(WorkerHeartbeat.last_seen_at.desc()).limit(1)
        )
    ).first()
    if beat is None:
        return {"state": "unknown", "last_seen_at": None}
    alive = beat.stopped_at is None and now - beat.last_seen_at <= WORKER_ALIVE_WITHIN
    state = "running" if alive else ("stopped" if beat.stopped_at else "unresponsive")
    return {
        "state": state,
        "worker_id": beat.worker_id,
        "version": beat.version,
        "started_at": _iso(beat.started_at),
        "last_seen_at": _iso(beat.last_seen_at),
        "stopped_at": _iso(beat.stopped_at),
        "active_jobs": beat.active_jobs,
    }


async def _sync(session: AsyncSession, settings: Settings) -> dict[str, Any]:
    # Totals describe the configured eduexport source only. Checkpoints of other sources
    # (synthetic generators) are listed per source by /sync-states; summing them here would
    # label synthetic records as records of the configured, possibly real, source.
    source: DataSource | None = None
    if settings.eduexport_source_id:
        try:
            source = await session.get(DataSource, uuid.UUID(settings.eduexport_source_id))
        except ValueError:
            source = None
    scope = SyncState.source_id == (source.id if source else None)
    row = (
        await session.execute(
            select(
                func.max(SyncState.last_success_at),
                func.max(SyncState.last_run_at),
                func.coalesce(func.sum(SyncState.records_synced), 0),
                func.count(),
            ).where(scope)
        )
    ).one()
    last_error = (
        await session.execute(
            select(SyncState.dataset, SyncState.last_error, SyncState.last_run_at)
            .where(scope, SyncState.last_error.is_not(None))
            .order_by(SyncState.last_run_at.desc().nulls_last())
            .limit(1)
        )
    ).first()
    contracts: dict[str, str] = {}
    if source is not None:
        contracts = {
            dataset: version
            for dataset, version in (
                await session.execute(
                    select(DataContract.dataset, DataContract.version).where(
                        DataContract.source_id == source.id,
                        DataContract.status == ContractStatus.ACTIVE.value,
                    )
                )
            ).all()
        }
    return {
        "mode": sync_mode(settings, source),
        # Host only: never the path, the key id's secret or anything that authenticates.
        "export": {
            "host": urlsplit(settings.eduexport_url or "").hostname,
            "key_configured": bool(settings.eduexport_key_id and settings.eduexport_secret),
            "contract_versions": contracts,
        },
        "configured": settings.eduexport_enabled,
        "real_data_approved": settings.eduexport_real_data_approved,
        "source": (
            {
                "name": source.name,
                "is_synthetic": source.is_synthetic,
                "is_active": source.is_active,
            }
            if source
            else None
        ),
        "datasets": int(row[3]),
        "records_synced": int(row[2]),
        "last_success_at": _iso(row[0]),
        "last_run_at": _iso(row[1]),
        "last_error": (
            {"dataset": last_error[0], "message": last_error[1], "at": _iso(last_error[2])}
            if last_error
            else None
        ),
    }


def sync_mode(settings: Settings, source: DataSource | None) -> str:
    """synthetic | not_configured | real_not_approved | real_approved (approval != connected:
    a run may still fail; the run history says whether data actually arrived)."""
    if source is not None and source.is_synthetic:
        return "synthetic"
    if not settings.eduexport_enabled or source is None:
        return "not_configured"
    return "real_approved" if settings.eduexport_real_data_approved else "real_not_approved"


async def _jobs(session: AsyncSession) -> dict[str, Any]:
    active = (
        await session.scalars(
            select(JobRun)
            .where(JobRun.status.in_((RunStatus.QUEUED.value, RunStatus.RUNNING.value)))
            .order_by(JobRun.created_at)
        )
    ).all()
    failed = (
        await session.scalars(
            select(JobRun)
            .where(JobRun.status.in_((RunStatus.FAILED.value, RunStatus.INTERRUPTED.value)))
            .order_by(JobRun.created_at.desc())
            .limit(1)
        )
    ).first()
    return {
        "active": [run_dict(r) for r in active],
        "last_failure": run_dict(failed) if failed else None,
    }


async def _ml(session: AsyncSession) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(
                ModelVersion.task,
                ModelVersion.training_status,
                ModelVersion.deployment_status,
                func.count(),
            ).group_by(
                ModelVersion.task, ModelVersion.training_status, ModelVersion.deployment_status
            )
        )
    ).all()
    tasks: dict[str, dict[str, int]] = {}
    for task, training, deployment, count in rows:
        bucket = tasks.setdefault(task, {"versions": 0, "deployed": 0, "training": 0})
        bucket["versions"] += int(count)
        if deployment == "deployed":
            bucket["deployed"] += int(count)
        if training in ("queued", "training"):
            bucket["training"] += int(count)
    return {"tasks": tasks}


def _backup(settings: Settings) -> dict[str, Any]:
    snapshot, stale = read_backup_snapshot(Path(settings.backup_status_file))
    if snapshot is None:
        return {"available": False, "stale": True}
    return {
        "available": True,
        "stale": stale,
        "generated_at": snapshot.get("generated_at"),
        "last_run": snapshot.get("last_run"),
        "last_backup": (snapshot.get("history") or [None])[0],
        "storage": snapshot.get("storage"),
    }


def run_dict(run: JobRun) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "kind": run.kind,
        "trigger": run.trigger,
        "status": run.status,
        "attempt": run.attempt,
        "created_at": _iso(run.created_at),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "heartbeat_at": _iso(run.heartbeat_at),
        "error_code": run.error_code,
        "error_message": run.error_message,
        "result": run.result,
    }


def event_dict(event: JobEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "ts": _iso(event.ts),
        "level": event.level,
        "component": event.component,
        "event": event.event,
        "run_id": str(event.run_id) if event.run_id else None,
        "details": event.details,
    }


RUN_EVENT_LIMIT = 500


def _count(value: Any) -> int:
    return value if isinstance(value, int) and value >= 0 else 0


def run_progress(run: JobRun, events: list[JobEvent]) -> dict[str, Any]:
    """Step list derived from a run's ``sync.*`` events (oldest first).

    A step still "running" when the run itself has ended is reported as "stopped".
    """
    steps: dict[str, dict[str, Any]] = {}
    for event in events:
        details = event.details or {}
        name = details.get("step")
        if not event.event.startswith("sync.") or not isinstance(name, str):
            continue
        step = steps.setdefault(
            name,
            {
                "step": name,
                "state": "running",
                "records": 0,
                "batches": 0,
                "received": 0,
                "duplicates": 0,
                "rejected": 0,
                "error": None,
                "started_at": _iso(event.ts),
                "finished_at": None,
            },
        )
        if event.event in ("sync.batch", "sync.step.finished"):
            step["records"] = _count(details.get("records"))
            step["batches"] = _count(details.get("batches"))
        if event.event == "sync.step.finished":
            for key in ("received", "duplicates", "rejected"):
                step[key] = _count(details.get(key))
        if event.event in ("sync.step.finished", "sync.step.failed"):
            error = details.get("error")
            step["error"] = error if isinstance(error, str) else None
            step["state"] = "failed" if step["error"] else "done"
            step["finished_at"] = _iso(event.ts)
    active = run.status in ACTIVE_STATUSES
    current = None
    for step in steps.values():
        if step["state"] == "running":
            if active:
                current = step["step"]
            else:
                step["state"] = "stopped"
    return {
        "steps": list(steps.values()),
        "current_step": current,
        "records": sum(s["records"] for s in steps.values()),
    }


async def status(session: AsyncSession, settings: Settings) -> dict[str, Any]:
    now = datetime.now(UTC)
    clickhouse_status, redis_status = await asyncio.gather(_clickhouse(settings), _redis(settings))
    return {
        "generated_at": now.isoformat(),
        "version": settings.code_version,
        "services": {
            "postgres": await _postgres(session),
            "clickhouse": clickhouse_status,
            "redis": redis_status,
        },
        "worker": await _worker(session, now),
        "sync": await _sync(session, settings),
        "jobs": await _jobs(session),
        "ml": await _ml(session),
        "backup": _backup(settings),
        "storage": {
            "object_store": settings.object_store.value,
            "event_retention_days": EVENT_RETENTION.days,
        },
    }


CURSOR_PREVIEW = 12


async def sync_states(session: AsyncSession) -> list[dict[str, Any]]:
    """Per-dataset checkpoints with the active contract version. Cursors are opaque source
    tokens; only a short prefix is shown, enough to see that they move."""
    states = (
        await session.execute(
            select(SyncState, DataSource.name, DataSource.is_synthetic)
            .join(DataSource, DataSource.id == SyncState.source_id)
            .order_by(DataSource.name, SyncState.dataset)
        )
    ).all()
    contracts = {
        (row.source_id, row.dataset): row.version
        for row in (
            await session.execute(
                select(DataContract.source_id, DataContract.dataset, DataContract.version).where(
                    DataContract.status == ContractStatus.ACTIVE.value
                )
            )
        ).all()
    }

    def preview(cursor: str | None) -> str | None:
        if cursor is None:
            return None
        return cursor if len(cursor) <= CURSOR_PREVIEW else cursor[:CURSOR_PREVIEW] + "…"

    return [
        {
            "source": name,
            "is_synthetic": synthetic,
            "dataset": state.dataset,
            "cursor": preview(state.cursor),
            "pending": state.pending_cursor is not None,
            "contract_version": contracts.get((state.source_id, state.dataset)),
            "records_synced": state.records_synced,
            "last_run_at": _iso(state.last_run_at),
            "last_success_at": _iso(state.last_success_at),
            "last_error": state.last_error,
        }
        for state, name, synthetic in states
    ]
