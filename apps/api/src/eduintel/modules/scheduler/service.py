"""Persistent catch-up scheduler for eduexport synchronization (docs/DESKTOP_ARCHITECTURE.md §3.4).

The worker calls ``tick`` every few minutes and once at startup. Whether a run is due is
read from ``scheduler_state`` in PostgreSQL, never from a wall-clock trigger, so a run
missed while the PC was off or asleep happens at the next tick after it comes back.

Rules:
- ``next_run_at = last_success_at + interval``; failures retry with backoff without moving
  ``last_success_at``. Changing the interval recomputes ``next_run_at`` only.
- Disabled by default. Nothing here touches sync cursors: the engine advances them only
  after a successful import, and ``reset`` stays an explicit CLI action.
- The approval gate is evaluated before any network call. A blocked attempt is recorded
  as a ``blocked`` run with its reasons; the engine re-checks the same rules itself.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from eduintel.core import locks
from eduintel.core.config import Settings
from eduintel.modules.data_sources.models import ContractStatus, DataContract, DataSource
from eduintel.modules.jobs import service as jobs
from eduintel.modules.jobs.models import RunStatus, RunTrigger, SchedulerState
from eduintel.modules.sync.engine import RECORD_DATASETS, Progress

logger = logging.getLogger(__name__)

Sessionmaker = async_sessionmaker[AsyncSession]
# The runner receives a reporter that records step progress as events on the run.
SyncRunner = Callable[[Progress], Awaitable[list[dict[str, Any]]]]

SYNC_KIND = "eduexport_sync"
KINDS = (SYNC_KIND,)
DEFAULT_INTERVAL_HOURS = 48
BACKOFF = (timedelta(minutes=30), timedelta(hours=2), timedelta(hours=6))


@dataclass(frozen=True)
class Gate:
    allowed: bool
    reasons: list[str] = field(default_factory=list)
    synthetic: bool | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"allowed": self.allowed, "reasons": self.reasons, "synthetic": self.synthetic}


@dataclass(frozen=True)
class TickResult:
    outcome: str  # locked | disabled | paused | not_due | deferred | blocked | busy | ran
    run_id: uuid.UUID | None = None
    status: str | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def backoff(failures: int) -> timedelta:
    return BACKOFF[min(max(failures, 1), len(BACKOFF)) - 1]


def next_after_success(state: SchedulerState, success_at: datetime) -> datetime:
    return success_at + timedelta(hours=state.interval_hours)


async def get_state(session: AsyncSession, kind: str) -> SchedulerState:
    """Return the state row, creating the disabled default on first use."""
    if kind not in KINDS:
        raise ValueError(f"unknown scheduled job kind: {kind}")
    state = await session.get(SchedulerState, kind)
    if state is None:
        state = SchedulerState(
            kind=kind,
            enabled=False,
            paused=False,
            interval_hours=DEFAULT_INTERVAL_HOURS,
            consecutive_failures=0,
        )
        session.add(state)
        await session.flush()
    return state


async def evaluate_gate(session: AsyncSession, settings: Settings) -> Gate:
    """Every rule that must hold before the sync may contact the source."""
    reasons: list[str] = []
    if not settings.eduexport_enabled:
        reasons.append("source_not_configured")
        return Gate(False, reasons)
    try:
        source_id = uuid.UUID(settings.eduexport_source_id or "")
    except ValueError:
        return Gate(False, ["source_id_invalid"])
    source = await session.get(DataSource, source_id)
    if source is None:
        return Gate(False, ["source_missing"])
    if not source.is_active:
        reasons.append("source_inactive")
    if not source.is_synthetic and not settings.eduexport_real_data_approved:
        reasons.append("real_data_not_approved")
    active = set(
        await session.scalars(
            select(DataContract.dataset).where(
                DataContract.source_id == source.id,
                DataContract.status == ContractStatus.ACTIVE.value,
            )
        )
    )
    reasons.extend(f"no_active_contract:{d}" for d in RECORD_DATASETS if d not in active)
    return Gate(not reasons, reasons, source.is_synthetic)


async def update_settings(
    session: AsyncSession,
    kind: str,
    *,
    actor: uuid.UUID | None,
    enabled: bool | None = None,
    paused: bool | None = None,
    interval_hours: int | None = None,
) -> SchedulerState:
    """Apply a settings change. Never touches sync cursors or ``last_success_at``."""
    state = await get_state(session, kind)
    now = _now()
    if interval_hours is not None:
        if not 1 <= interval_hours <= 168:
            raise ValueError("interval_hours must be between 1 and 168")
        state.interval_hours = interval_hours
        if state.last_success_at is not None and state.consecutive_failures == 0:
            state.next_run_at = next_after_success(state, state.last_success_at)
    if enabled is not None:
        state.enabled = enabled
        if enabled and state.next_run_at is None:
            state.next_run_at = (
                next_after_success(state, state.last_success_at) if state.last_success_at else now
            )
    if paused is not None:
        state.paused = paused
    state.updated_by = actor
    await session.flush()
    return state


async def _record_blocked(
    sessionmaker: Sessionmaker,
    kind: str,
    trigger: RunTrigger,
    gate: Gate,
    *,
    requested_by: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
) -> uuid.UUID:
    if run_id is None:
        run_id = await jobs.start_run(sessionmaker, kind, trigger, requested_by=requested_by)
    await jobs.finish_run(
        sessionmaker,
        run_id,
        RunStatus.BLOCKED,
        result={"gate": gate.as_dict()},
        error="blocked: " + ", ".join(gate.reasons),
    )
    return run_id


async def record_blocked(
    sessionmaker: Sessionmaker,
    kind: str,
    trigger: RunTrigger,
    gate: Gate,
    *,
    requested_by: uuid.UUID | None = None,
) -> uuid.UUID:
    """Record a refused attempt (e.g. a manual run request) as a ``blocked`` run."""
    return await _record_blocked(sessionmaker, kind, trigger, gate, requested_by=requested_by)


async def _settle(
    sessionmaker: Sessionmaker, kind: str, run_id: uuid.UUID, *, succeeded: bool
) -> None:
    async with sessionmaker() as session:
        state = await get_state(session, kind)
        now = _now()
        state.last_run_id = run_id
        if succeeded:
            state.last_success_at = now
            state.consecutive_failures = 0
            state.next_run_at = next_after_success(state, now)
        else:
            state.consecutive_failures += 1
            state.next_run_at = now + backoff(state.consecutive_failures)
        await session.commit()


def _progress_reporter(sessionmaker: Sessionmaker, kind: str, tracked: dict[str, Any]) -> Progress:
    run_id = uuid.UUID(tracked["run_id"])

    async def report(event: str, details: dict[str, Any]) -> None:
        level = "warning" if event.endswith("failed") or details.get("error") else "info"
        await jobs.record_event(sessionmaker, level, kind, event, run_id=run_id, details=details)

    return report


async def execute(
    sessionmaker: Sessionmaker,
    settings: Settings,
    runner: SyncRunner,
    *,
    kind: str = SYNC_KIND,
    trigger: RunTrigger,
    worker_id: str | None = None,
    queued_run_id: uuid.UUID | None = None,
) -> tuple[uuid.UUID | None, str]:
    """Gate, then run the sync as a tracked job and update the schedule.

    Returns ``(run_id, status)``; status is ``busy`` when another run is active.
    """
    async with sessionmaker() as session:
        gate = await evaluate_gate(session, settings)
    if queued_run_id is not None and not await jobs.claim_run(
        sessionmaker, queued_run_id, worker_id
    ):
        return queued_run_id, "not_claimable"
    if not gate.allowed:
        run_id = await _record_blocked(sessionmaker, kind, trigger, gate, run_id=queued_run_id)
        if trigger is RunTrigger.SCHEDULE:
            # Configuration, not a transient error: look again after one interval.
            async with sessionmaker() as session:
                state = await get_state(session, kind)
                state.last_run_id = run_id
                state.next_run_at = _now() + timedelta(hours=state.interval_hours)
                await session.commit()
        return run_id, RunStatus.BLOCKED.value
    result: dict[str, Any] = {}
    try:
        async with jobs.tracked_run(
            sessionmaker, kind, trigger, worker_id=worker_id, claimed_run_id=queued_run_id
        ) as tracked:
            result = tracked
            result["gate"] = gate.as_dict()
            result["datasets"] = await runner(_progress_reporter(sessionmaker, kind, tracked))
    except jobs.JobAlreadyRunningError:
        return None, "busy"
    except Exception:
        if "run_id" not in result:
            raise  # the run could not even be recorded (database error)
        run_id = uuid.UUID(result["run_id"])
        logger.exception("scheduled sync failed", extra={"run": str(run_id)})
        await _settle(sessionmaker, kind, run_id, succeeded=False)
        return run_id, RunStatus.FAILED.value
    run_id = uuid.UUID(result["run_id"])
    await _settle(sessionmaker, kind, run_id, succeeded=True)
    return run_id, RunStatus.SUCCEEDED.value


async def tick(  # noqa: PLR0911  (one early return per tick outcome)
    sessionmaker: Sessionmaker,
    settings: Settings,
    runner: SyncRunner,
    *,
    kind: str = SYNC_KIND,
    worker_id: str | None = None,
    now: datetime | None = None,
) -> TickResult:
    """Run the job if it is due. Safe to call concurrently and repeatedly."""
    async with locks.try_lock(sessionmaker, locks.SCHEDULER_LOCK) as won:
        if not won:
            return TickResult("locked")
        await jobs.recover_stale_runs(sessionmaker)
        async with sessionmaker() as session:
            state = await get_state(session, kind)
            await session.commit()
            if not state.enabled:
                return TickResult("disabled")
            if state.paused:
                return TickResult("paused")
            current = now or _now()
            if state.next_run_at is not None and state.next_run_at > current:
                return TickResult("not_due")
            if await locks.backup_running(session):
                await jobs.record_event(
                    sessionmaker, "info", kind, "run.deferred", details={"reason": "backup_running"}
                )
                return TickResult("deferred")
        run_id, status = await execute(
            sessionmaker,
            settings,
            runner,
            kind=kind,
            trigger=RunTrigger.SCHEDULE,
            worker_id=worker_id,
        )
        if status == "busy":
            return TickResult("busy")
        outcome = "blocked" if status == RunStatus.BLOCKED.value else "ran"
        return TickResult(outcome, run_id, status)


def state_dict(state: SchedulerState) -> dict[str, Any]:
    return {
        "kind": state.kind,
        "enabled": state.enabled,
        "paused": state.paused,
        "interval_hours": state.interval_hours,
        "last_success_at": state.last_success_at.isoformat() if state.last_success_at else None,
        "next_run_at": state.next_run_at.isoformat() if state.next_run_at else None,
        "last_run_id": str(state.last_run_id) if state.last_run_id else None,
        "consecutive_failures": state.consecutive_failures,
        "updated_at": state.updated_at.isoformat() if state.updated_at else None,
    }
