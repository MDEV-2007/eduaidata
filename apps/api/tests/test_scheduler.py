"""Persistent two-day sync scheduler (desktop Phase 2). Synthetic sources and a fake
sync runner only: no network, no real data."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import delete, select, update

from eduintel.core import locks
from eduintel.core.config import Settings
from eduintel.core.db import Database
from eduintel.modules.identity.rbac import Role
from eduintel.modules.jobs import service as jobs
from eduintel.modules.jobs.models import (
    ACTIVE_STATUSES,
    JobEvent,
    JobRun,
    RunStatus,
    RunTrigger,
    SchedulerState,
)
from eduintel.modules.scheduler import service as scheduler
from eduintel.modules.sync.models import SyncState

from .conftest import LoginAs, MakeUser, RecordingQueue
from .test_data_platform import Platform, _source, platform  # noqa: F401  (fixtures)

KIND = scheduler.SYNC_KIND


class FakeRunner:
    def __init__(self, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    async def __call__(self, progress: Any) -> list[dict[str, Any]]:
        self.calls += 1
        await progress("sync.step.started", {"step": "assessment_attempts"})
        await progress("sync.batch", {"step": "assessment_attempts", "batches": 1, "records": 3})
        if self.fail:
            raise RuntimeError("source unavailable (synthetic)")
        return [{"dataset": "assessment_attempts", "records": 3, "error": None}]


@pytest.fixture(autouse=True)
async def _clean(db: Database) -> AsyncIterator[None]:
    async def reset() -> None:
        async with db.sessionmaker() as s:
            await s.execute(delete(SchedulerState).where(SchedulerState.kind == KIND))
            await s.execute(
                update(JobRun)
                .where(JobRun.kind == KIND, JobRun.status.in_(ACTIVE_STATUSES))
                .values(status="interrupted")
            )
            await s.commit()

    await reset()
    yield
    await reset()


@pytest.fixture
def configured(settings: Settings, platform: Platform, monkeypatch: pytest.MonkeyPatch) -> Platform:
    """Point the settings at the synthetic platform source (no request is ever made)."""
    monkeypatch.setattr(settings, "eduexport_url", "https://eduexport.invalid")
    monkeypatch.setattr(settings, "eduexport_key_id", "k-test")
    monkeypatch.setattr(settings, "eduexport_secret", SecretStr("s-test"))
    monkeypatch.setattr(settings, "eduexport_source_id", str(platform.source))
    return platform


async def _state(db: Database) -> SchedulerState:
    async with db.sessionmaker() as s:
        state = await s.get(SchedulerState, KIND)
        assert state is not None
        return state


async def _enable(db: Database, **kw: Any) -> None:
    async with db.sessionmaker() as s:
        await scheduler.update_settings(s, KIND, actor=None, enabled=True, **kw)
        await s.commit()


async def _set(db: Database, **values: Any) -> None:
    async with db.sessionmaker() as s:
        await s.execute(update(SchedulerState).where(SchedulerState.kind == KIND).values(**values))
        await s.commit()


async def _run(db: Database, run_id: uuid.UUID | None) -> JobRun:
    assert run_id is not None
    async with db.sessionmaker() as s:
        run = await s.get(JobRun, run_id)
        assert run is not None
        return run


async def test_disabled_by_default_and_paused(db: Database, settings: Settings) -> None:
    runner = FakeRunner()
    assert (await scheduler.tick(db.sessionmaker, settings, runner)).outcome == "disabled"
    state = await _state(db)
    assert state.enabled is False and state.interval_hours == 48 and state.next_run_at is None
    await _enable(db)
    await _set(db, paused=True)
    assert (await scheduler.tick(db.sessionmaker, settings, runner)).outcome == "paused"
    assert runner.calls == 0


async def test_two_day_interval_and_missed_run_recovery(
    db: Database, settings: Settings, configured: Platform
) -> None:
    runner = FakeRunner()
    await _enable(db)
    first = await scheduler.tick(db.sessionmaker, settings, runner)
    assert first.outcome == "ran" and first.status == "succeeded" and runner.calls == 1
    state = await _state(db)
    assert state.last_success_at is not None and state.next_run_at is not None
    assert state.next_run_at - state.last_success_at == timedelta(hours=48)
    run = await _run(db, first.run_id)
    assert run.trigger == "schedule" and run.result["gate"]["allowed"] is True
    async with db.sessionmaker() as session:
        steps = list(
            await session.scalars(
                select(JobEvent.event)
                .where(JobEvent.run_id == first.run_id, JobEvent.event.like("sync.%"))
                .order_by(JobEvent.id)
            )
        )
    assert steps == ["sync.step.started", "sync.batch"]  # progress lands on the run

    # Ticks before the due time do nothing, including one just before it.
    for later in (timedelta(minutes=10), timedelta(hours=47, minutes=59)):
        tick = await scheduler.tick(
            db.sessionmaker, settings, runner, now=state.last_success_at + later
        )
        assert tick.outcome == "not_due"
    assert runner.calls == 1

    # PC was off past the due time: the state survives in PostgreSQL, the next tick runs it.
    await _set(db, next_run_at=datetime.now(UTC) - timedelta(days=3))
    assert (await scheduler.tick(db.sessionmaker, settings, runner)).outcome == "ran"
    assert runner.calls == 2
    # Only one catch-up run, not one per missed interval.
    assert (await scheduler.tick(db.sessionmaker, settings, runner)).outcome == "not_due"


async def test_failures_back_off_without_moving_last_success(
    db: Database, settings: Settings, configured: Platform
) -> None:
    await _enable(db)
    assert (await scheduler.tick(db.sessionmaker, settings, FakeRunner())).status == "succeeded"
    success_at = (await _state(db)).last_success_at

    failing = FakeRunner(fail=True)
    await _set(db, next_run_at=datetime.now(UTC) - timedelta(minutes=1))
    tick = await scheduler.tick(db.sessionmaker, settings, failing)
    assert tick.status == "failed"
    run = await _run(db, tick.run_id)
    assert run.error_code == "RuntimeError" and "synthetic" in (run.error_message or "")
    state = await _state(db)
    assert state.last_success_at == success_at and state.consecutive_failures == 1
    assert state.next_run_at is not None
    assert timedelta(minutes=29) < state.next_run_at - datetime.now(UTC) <= timedelta(minutes=30)

    await _set(db, next_run_at=datetime.now(UTC) - timedelta(minutes=1))
    await scheduler.tick(db.sessionmaker, settings, failing)
    state = await _state(db)
    assert state.consecutive_failures == 2
    assert timedelta(hours=1, minutes=59) < state.next_run_at - datetime.now(UTC)  # type: ignore[operator]

    await _set(db, next_run_at=datetime.now(UTC) - timedelta(minutes=1))
    assert (await scheduler.tick(db.sessionmaker, settings, FakeRunner())).status == "succeeded"
    state = await _state(db)
    assert state.consecutive_failures == 0 and state.last_success_at > success_at  # type: ignore[operator]


async def test_gate_blocks_without_calling_the_source(
    db: Database,
    settings: Settings,
    platform: Platform,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = FakeRunner()
    await _enable(db)
    tick = await scheduler.tick(db.sessionmaker, settings, runner)
    assert tick.outcome == "blocked" and runner.calls == 0
    run = await _run(db, tick.run_id)
    assert run.status == "blocked"
    assert run.result["gate"]["reasons"] == ["source_not_configured"]
    state = await _state(db)
    assert state.last_success_at is None and state.consecutive_failures == 0
    assert state.next_run_at is not None and state.next_run_at > datetime.now(UTC) + timedelta(
        hours=47
    )

    # A real (non-synthetic) source stays blocked without the explicit approval, and its
    # contracts cannot be active while the legal basis is pending.
    real = await _source(platform.admin, platform.org, source_type="platform")
    monkeypatch.setattr(settings, "eduexport_url", "https://eduexport.invalid")
    monkeypatch.setattr(settings, "eduexport_key_id", "k-test")
    monkeypatch.setattr(settings, "eduexport_secret", SecretStr("s-test"))
    monkeypatch.setattr(settings, "eduexport_source_id", real)
    assert settings.eduexport_real_data_approved is False
    async with db.sessionmaker() as s:
        gate = await scheduler.evaluate_gate(s, settings)
    assert gate.allowed is False and "real_data_not_approved" in gate.reasons
    assert any(r.startswith("no_active_contract:") for r in gate.reasons)


async def test_interval_change_never_touches_cursors(
    db: Database, settings: Settings, configured: Platform
) -> None:
    async with db.sessionmaker() as s:
        s.add(
            SyncState(
                source_id=configured.source,
                dataset="assessment_attempts",
                cursor="cursor-42",
                records_synced=7,
            )
        )
        await s.commit()
    await _enable(db)
    await scheduler.tick(db.sessionmaker, settings, FakeRunner())
    success_at = (await _state(db)).last_success_at
    assert success_at is not None

    async with db.sessionmaker() as s:
        await scheduler.update_settings(s, KIND, actor=None, interval_hours=24)
        await scheduler.update_settings(s, KIND, actor=None, enabled=False)
        await scheduler.update_settings(s, KIND, actor=None, enabled=True)
        await s.commit()
    state = await _state(db)
    assert state.last_success_at == success_at
    assert state.next_run_at == success_at + timedelta(hours=24)
    async with db.sessionmaker() as s:
        row = (
            await s.scalars(select(SyncState).where(SyncState.source_id == configured.source))
        ).one()
    assert row.cursor == "cursor-42" and row.records_synced == 7
    with pytest.raises(ValueError, match="interval_hours"):
        async with db.sessionmaker() as s:
            await scheduler.update_settings(s, KIND, actor=None, interval_hours=0)


async def test_no_duplicate_runs(db: Database, settings: Settings, configured: Platform) -> None:
    await _enable(db)
    runner = FakeRunner()
    # Another tick (another worker process) holds the scheduler lock.
    async with locks.try_lock(db.sessionmaker, locks.SCHEDULER_LOCK) as won:
        assert won
        assert (await scheduler.tick(db.sessionmaker, settings, runner)).outcome == "locked"
    # A manual run is already active.
    active = await jobs.start_run(db.sessionmaker, KIND, RunTrigger.MANUAL)
    assert (await scheduler.tick(db.sessionmaker, settings, runner)).outcome == "busy"
    assert runner.calls == 0
    await jobs.finish_run(db.sessionmaker, active, RunStatus.SUCCEEDED)
    assert (await scheduler.tick(db.sessionmaker, settings, runner)).outcome == "ran"


async def test_backup_defers_the_run(
    db: Database, settings: Settings, configured: Platform
) -> None:
    await _enable(db)
    runner = FakeRunner()
    async with locks.backup_lock(settings.database_url.get_secret_value()):
        assert (await scheduler.tick(db.sessionmaker, settings, runner)).outcome == "deferred"
    assert runner.calls == 0
    assert (await scheduler.tick(db.sessionmaker, settings, runner)).outcome == "ran"


async def test_scheduler_api_and_manual_run(
    db: Database,
    settings: Settings,
    platform: Platform,
    make_user: MakeUser,
    login_as: LoginAs,
    monkeypatch: pytest.MonkeyPatch,
    app: Any,
) -> None:
    admin = await login_as(await make_user((Role.SUPER_ADMIN, None), mfa=True))
    viewer = platform.admin  # platform admin: may read, may not change

    listing = (await viewer.get("/api/v1/desktop/scheduler")).json()["items"]
    assert listing[0]["kind"] == KIND and listing[0]["enabled"] is False
    assert listing[0]["gate"] == {
        "allowed": False,
        "reasons": ["source_not_configured"],
        "synthetic": None,
    }
    assert (
        await viewer.patch(f"/api/v1/desktop/scheduler/{KIND}", json={"enabled": True})
    ).status_code == 403
    assert (await viewer.post(f"/api/v1/desktop/scheduler/{KIND}/run")).status_code == 403
    assert (await admin.patch("/api/v1/desktop/scheduler/other", json={})).status_code == 404
    bad = await admin.patch(f"/api/v1/desktop/scheduler/{KIND}", json={"interval_hours": 500})
    assert bad.status_code == 422

    updated = await admin.patch(
        f"/api/v1/desktop/scheduler/{KIND}", json={"enabled": True, "interval_hours": 72}
    )
    assert updated.status_code == 200
    assert updated.json()["enabled"] is True and updated.json()["interval_hours"] == 72

    blocked = await admin.post(f"/api/v1/desktop/scheduler/{KIND}/run")
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "sync_blocked"
    history = (await admin.get("/api/v1/desktop/jobs", params={"kind": KIND})).json()["items"]
    assert history[0]["status"] == "blocked" and history[0]["trigger"] == "manual"

    monkeypatch.setattr(settings, "eduexport_url", "https://eduexport.invalid")
    monkeypatch.setattr(settings, "eduexport_key_id", "k-test")
    monkeypatch.setattr(settings, "eduexport_secret", SecretStr("s-test"))
    monkeypatch.setattr(settings, "eduexport_source_id", str(platform.source))
    queue: RecordingQueue = app.state.job_queue
    queued = await admin.post(f"/api/v1/desktop/scheduler/{KIND}/run")
    assert queued.status_code == 202, queued.text
    run_id = uuid.UUID(queued.json()["run_id"])
    assert queue.enqueued[-1] == run_id
    again = await admin.post(f"/api/v1/desktop/scheduler/{KIND}/run")
    assert again.status_code == 409 and again.json()["error"]["code"] == "job_already_running"

    # What the worker's run_scheduled function does with the queued run.
    runner = FakeRunner()
    result = await scheduler.execute(
        db.sessionmaker,
        settings,
        runner,
        trigger=RunTrigger.MANUAL,
        worker_id="w",
        queued_run_id=run_id,
    )
    assert result == (run_id, "succeeded") and runner.calls == 1
    run = await _run(db, run_id)
    assert run.status == "succeeded" and run.worker_id == "w" and run.started_at is not None
    # Claiming twice (arq retry) does nothing.
    assert await scheduler.execute(
        db.sessionmaker, settings, runner, trigger=RunTrigger.MANUAL, queued_run_id=run_id
    ) == (run_id, "not_claimable")
    state = (await admin.get("/api/v1/desktop/scheduler")).json()["items"][0]
    assert state["last_run_id"] == str(run_id) and state["consecutive_failures"] == 0
    assert state["gate"]["allowed"] is True and state["gate"]["synthetic"] is True


async def test_queued_run_never_picked_up_is_recovered(db: Database) -> None:
    run_id = await jobs.queue_run(db.sessionmaker, KIND, RunTrigger.MANUAL)
    async with db.sessionmaker() as s:
        await s.execute(
            update(JobRun)
            .where(JobRun.id == run_id)
            .values(created_at=datetime.now(UTC) - timedelta(hours=1))
        )
        await s.commit()
    await jobs.recover_stale_runs(db.sessionmaker)
    assert (await _run(db, run_id)).status == "interrupted"
    assert not await jobs.claim_run(db.sessionmaker, run_id, "late-worker")
