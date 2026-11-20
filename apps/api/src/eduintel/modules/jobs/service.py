"""Record background job runs and events; recover runs left behind by a dead worker.

All writes use short, separate sessions so a failing job cannot roll back its own history.
Error text and event details are redacted (``core.logging.redact``) and size-bounded before
they are stored, because the desktop UI shows them.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from eduintel.core.errors import ConflictError
from eduintel.core.logging import redact, redact_text
from eduintel.modules.jobs.models import (
    ACTIVE_STATUSES,
    JobEvent,
    JobRun,
    RunStatus,
    RunTrigger,
    WorkerHeartbeat,
)

logger = logging.getLogger(__name__)

Sessionmaker = async_sessionmaker[AsyncSession]

MAX_ERROR_CHARS = 500
MAX_DETAILS_CHARS = 4000
RUN_STALE_AFTER = timedelta(minutes=15)
RUN_HEARTBEAT_SECONDS = 60
EVENT_RETENTION = timedelta(days=30)
FINAL_STATUSES = frozenset(
    {
        RunStatus.SUCCEEDED,
        RunStatus.FAILED,
        RunStatus.SKIPPED,
        RunStatus.BLOCKED,
        RunStatus.INTERRUPTED,
    }
)


class JobAlreadyRunningError(ConflictError):
    code = "job_already_running"


def _now() -> datetime:
    return datetime.now(UTC)


def _error_text(error: BaseException | str) -> str:
    text = error if isinstance(error, str) else (str(error) or type(error).__name__)
    return redact_text(text)[:MAX_ERROR_CHARS]


def _bounded(details: dict[str, Any] | None) -> dict[str, Any]:
    if not details:
        return {}
    clean: dict[str, Any] = redact(details)
    if len(json.dumps(clean, default=str)) > MAX_DETAILS_CHARS:
        return {"truncated": True, "keys": sorted(clean)[:50]}
    # Round-trip so non-JSON values (datetimes, UUIDs) are stored as strings.
    stored: dict[str, Any] = json.loads(json.dumps(clean, default=str))
    return stored


async def record_event(
    sessionmaker: Sessionmaker,
    level: str,
    component: str,
    event: str,
    *,
    run_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    async with sessionmaker() as session:
        session.add(
            JobEvent(
                level=level,
                component=component[:40],
                event=event[:80],
                run_id=run_id,
                details=_bounded(details),
            )
        )
        await session.commit()


async def start_run(
    sessionmaker: Sessionmaker,
    kind: str,
    trigger: RunTrigger,
    *,
    worker_id: str | None = None,
    requested_by: uuid.UUID | None = None,
) -> uuid.UUID:
    """Create a ``running`` run. Raises ``JobAlreadyRunningError`` if one is active."""
    now = _now()
    run = JobRun(
        id=uuid.uuid4(),
        kind=kind,
        trigger=trigger.value,
        status=RunStatus.RUNNING.value,
        worker_id=worker_id,
        requested_by=requested_by,
        attempt=1,
        started_at=now,
        heartbeat_at=now,
        result={},
    )
    async with sessionmaker() as session:
        session.add(run)
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise JobAlreadyRunningError(f"A {kind} run is already active") from exc
    await record_event(
        sessionmaker, "info", kind, "run.started", run_id=run.id, details={"trigger": trigger.value}
    )
    return run.id


async def queue_run(
    sessionmaker: Sessionmaker,
    kind: str,
    trigger: RunTrigger,
    *,
    requested_by: uuid.UUID | None = None,
) -> uuid.UUID:
    """Create a ``queued`` run for a worker to claim. Raises ``JobAlreadyRunningError``."""
    run = JobRun(
        id=uuid.uuid4(),
        kind=kind,
        trigger=trigger.value,
        status=RunStatus.QUEUED.value,
        requested_by=requested_by,
        attempt=1,
        result={},
    )
    async with sessionmaker() as session:
        session.add(run)
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise JobAlreadyRunningError(f"A {kind} run is already active") from exc
    await record_event(
        sessionmaker, "info", kind, "run.queued", run_id=run.id, details={"trigger": trigger.value}
    )
    return run.id


async def claim_run(sessionmaker: Sessionmaker, run_id: uuid.UUID, worker_id: str | None) -> bool:
    """Move a queued run to running. False if it is no longer queued (e.g. recovered)."""
    now = _now()
    async with sessionmaker() as session:
        claimed = await session.scalar(
            update(JobRun)
            .where(JobRun.id == run_id, JobRun.status == RunStatus.QUEUED.value)
            .values(
                status=RunStatus.RUNNING.value,
                worker_id=worker_id,
                started_at=now,
                heartbeat_at=now,
            )
            .returning(JobRun.kind)
        )
        await session.commit()
    if claimed is None:
        return False
    await record_event(sessionmaker, "info", claimed, "run.started", run_id=run_id)
    return True


async def finish_run(
    sessionmaker: Sessionmaker,
    run_id: uuid.UUID,
    status: RunStatus,
    *,
    result: dict[str, Any] | None = None,
    error: BaseException | str | None = None,
) -> bool:
    """Close an active run. Returns False if it was already closed (e.g. recovered)."""
    if status not in FINAL_STATUSES:
        raise ValueError(f"{status} is not a final status")
    values: dict[str, Any] = {"status": status.value, "finished_at": _now()}
    if result is not None:
        values["result"] = _bounded(result)
    if error is not None:
        values["error_code"] = ("error" if isinstance(error, str) else type(error).__name__)[:60]
        values["error_message"] = _error_text(error)
    async with sessionmaker() as session:
        updated = await session.execute(
            update(JobRun)
            .where(JobRun.id == run_id, JobRun.status.in_(ACTIVE_STATUSES))
            .values(**values)
            .returning(JobRun.kind)
        )
        kind = updated.scalar_one_or_none()
        await session.commit()
    if kind is None:
        return False
    level = "info" if status in (RunStatus.SUCCEEDED, RunStatus.SKIPPED) else "warning"
    if status is RunStatus.FAILED:
        level = "error"
    await record_event(
        sessionmaker,
        level,
        kind,
        f"run.{status.value}",
        run_id=run_id,
        details={"error": values.get("error_message")} if error is not None else None,
    )
    return True


async def heartbeat_run(sessionmaker: Sessionmaker, run_id: uuid.UUID) -> None:
    async with sessionmaker() as session:
        await session.execute(
            update(JobRun)
            .where(JobRun.id == run_id, JobRun.status == RunStatus.RUNNING.value)
            .values(heartbeat_at=_now())
        )
        await session.commit()


async def _interrupt(sessionmaker: Sessionmaker, condition: Any, reason: str) -> int:
    async with sessionmaker() as session:
        rows = (
            await session.execute(
                update(JobRun)
                .where(JobRun.status.in_(ACTIVE_STATUSES), condition)
                .values(
                    status=RunStatus.INTERRUPTED.value,
                    finished_at=_now(),
                    error_code="interrupted",
                    error_message=reason,
                )
                .returning(JobRun.id, JobRun.kind)
            )
        ).all()
        await session.commit()
    for run_id, kind in rows:
        await record_event(
            sessionmaker,
            "warning",
            kind,
            "run.interrupted",
            run_id=run_id,
            details={"reason": reason},
        )
    return len(rows)


async def recover_stale_runs(
    sessionmaker: Sessionmaker, stale_after: timedelta = RUN_STALE_AFTER
) -> int:
    """Mark runs whose heartbeat stopped (worker killed, PC powered off) or that were never
    picked up from the queue as interrupted."""
    cutoff = _now() - stale_after
    return await _interrupt(
        sessionmaker,
        func.coalesce(JobRun.heartbeat_at, JobRun.started_at, JobRun.created_at) < cutoff,
        "no heartbeat; worker stopped or never picked up the run",
    )


async def interrupt_worker_runs(sessionmaker: Sessionmaker, worker_id: str) -> int:
    """Close the runs owned by a worker that is shutting down."""
    return await _interrupt(
        sessionmaker, JobRun.worker_id == worker_id, "worker shut down during the run"
    )


@asynccontextmanager
async def tracked_run(
    sessionmaker: Sessionmaker,
    kind: str,
    trigger: RunTrigger,
    *,
    worker_id: str | None = None,
    requested_by: uuid.UUID | None = None,
    claimed_run_id: uuid.UUID | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Run a block as a recorded job. The yielded dict becomes the run's ``result``.

    Success -> ``succeeded``; exception -> ``failed`` (re-raised); cancellation (worker
    shutdown) -> ``interrupted`` (re-raised). A heartbeat keeps the run from being
    recovered as stale while it is alive. ``claimed_run_id`` tracks a run the caller has
    already moved to running (``claim_run``) instead of creating one.
    """
    run_id = claimed_run_id or await start_run(
        sessionmaker, kind, trigger, worker_id=worker_id, requested_by=requested_by
    )
    result: dict[str, Any] = {"run_id": str(run_id)}

    async def beat() -> None:
        while True:
            await asyncio.sleep(RUN_HEARTBEAT_SECONDS)
            try:
                await heartbeat_run(sessionmaker, run_id)
            except Exception:
                logger.warning("run heartbeat failed", exc_info=True, extra={"run": str(run_id)})

    beater = asyncio.create_task(beat())
    try:
        yield result
    except asyncio.CancelledError:
        await asyncio.shield(
            finish_run(sessionmaker, run_id, RunStatus.INTERRUPTED, error="cancelled")
        )
        raise
    except Exception as exc:
        await finish_run(
            sessionmaker,
            run_id,
            RunStatus.FAILED,
            result={k: v for k, v in result.items() if k != "run_id"},
            error=exc,
        )
        raise
    else:
        await finish_run(
            sessionmaker,
            run_id,
            RunStatus.SUCCEEDED,
            result={k: v for k, v in result.items() if k != "run_id"},
        )
    finally:
        beater.cancel()
        with suppress(asyncio.CancelledError):
            await beater


async def prune_events(sessionmaker: Sessionmaker, older_than: timedelta = EVENT_RETENTION) -> int:
    async with sessionmaker() as session:
        result = await session.execute(
            delete(JobEvent).where(JobEvent.ts < _now() - older_than).returning(JobEvent.id)
        )
        count = len(result.all())
        await session.commit()
    return count


async def worker_beat(
    sessionmaker: Sessionmaker,
    worker_id: str,
    *,
    hostname: str,
    version: str,
    started_at: datetime,
) -> None:
    now = _now()
    async with sessionmaker() as session:
        active = await session.scalar(
            select(func.count())
            .select_from(JobRun)
            .where(JobRun.worker_id == worker_id, JobRun.status == RunStatus.RUNNING.value)
        )
        stmt = insert(WorkerHeartbeat).values(
            worker_id=worker_id,
            hostname=hostname[:255],
            version=version[:64],
            started_at=started_at,
            last_seen_at=now,
            active_jobs=int(active or 0),
        )
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=[WorkerHeartbeat.worker_id],
                set_={"last_seen_at": now, "active_jobs": stmt.excluded.active_jobs},
            )
        )
        await session.commit()


async def worker_stopped(sessionmaker: Sessionmaker, worker_id: str) -> None:
    now = _now()
    async with sessionmaker() as session:
        await session.execute(
            update(WorkerHeartbeat)
            .where(WorkerHeartbeat.worker_id == worker_id)
            .values(last_seen_at=now, stopped_at=now, active_jobs=0)
        )
        await session.commit()
