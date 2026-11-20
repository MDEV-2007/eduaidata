"""Job-run history, event log and worker heartbeats (desktop Phase 1). Synthetic only."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, update

from eduintel.core.db import Database
from eduintel.modules.jobs import service as jobs
from eduintel.modules.jobs.models import JobEvent, JobRun, RunStatus, RunTrigger, WorkerHeartbeat


def _kind() -> str:
    return f"test_{uuid.uuid4().hex[:10]}"


async def _run(db: Database, run_id: uuid.UUID) -> JobRun:
    async with db.sessionmaker() as s:
        run = await s.get(JobRun, run_id)
        assert run is not None
        return run


async def _events(db: Database, run_id: uuid.UUID) -> list[str]:
    async with db.sessionmaker() as s:
        rows = await s.scalars(
            select(JobEvent.event).where(JobEvent.run_id == run_id).order_by(JobEvent.id)
        )
        return list(rows)


async def test_only_one_active_run_per_kind(db: Database) -> None:
    kind = _kind()
    first = await jobs.start_run(db.sessionmaker, kind, RunTrigger.MANUAL)
    with pytest.raises(jobs.JobAlreadyRunningError):
        await jobs.start_run(db.sessionmaker, kind, RunTrigger.SCHEDULE)
    # Another kind is independent.
    other = await jobs.start_run(db.sessionmaker, _kind(), RunTrigger.SCHEDULE)
    assert await jobs.finish_run(db.sessionmaker, first, RunStatus.SUCCEEDED, result={"n": 1})
    # Finished runs no longer block.
    again = await jobs.start_run(db.sessionmaker, kind, RunTrigger.SCHEDULE)
    assert again != first
    for run_id in (other, again):
        await jobs.finish_run(db.sessionmaker, run_id, RunStatus.SKIPPED)
    assert (await _run(db, first)).result == {"n": 1}


async def test_finish_is_idempotent_and_rejects_non_final(db: Database) -> None:
    run_id = await jobs.start_run(db.sessionmaker, _kind(), RunTrigger.MANUAL)
    with pytest.raises(ValueError, match="final"):
        await jobs.finish_run(db.sessionmaker, run_id, RunStatus.RUNNING)
    assert await jobs.finish_run(db.sessionmaker, run_id, RunStatus.FAILED, error="boom")
    assert not await jobs.finish_run(db.sessionmaker, run_id, RunStatus.SUCCEEDED)
    run = await _run(db, run_id)
    assert run.status == "failed" and run.error_message == "boom" and run.finished_at
    assert await _events(db, run_id) == ["run.started", "run.failed"]


async def test_errors_and_details_are_redacted_and_bounded(db: Database) -> None:
    run_id = await jobs.start_run(db.sessionmaker, _kind(), RunTrigger.MANUAL)
    secret_error = RuntimeError(
        "login failed for teacher@example.com with Bearer abc.def " + "x" * 900
    )
    await jobs.finish_run(db.sessionmaker, run_id, RunStatus.FAILED, error=secret_error)
    run = await _run(db, run_id)
    assert run.error_code == "RuntimeError"
    assert run.error_message is not None and len(run.error_message) <= jobs.MAX_ERROR_CHARS
    assert "teacher@example.com" not in run.error_message and "abc.def" not in run.error_message

    await jobs.record_event(
        db.sessionmaker,
        "info",
        "test",
        "secrets",
        run_id=run_id,
        details={"password": "hunter2", "note": "call +998 90 123 45 67"},
    )
    await jobs.record_event(
        db.sessionmaker, "info", "test", "huge", run_id=run_id, details={"blob": "y" * 10_000}
    )
    async with db.sessionmaker() as s:
        details = {
            e.event: e.details
            for e in await s.scalars(select(JobEvent).where(JobEvent.run_id == run_id))
        }
    assert details["secrets"]["password"] == "[REDACTED]"
    assert "123 45 67" not in details["secrets"]["note"]
    assert details["huge"] == {"truncated": True, "keys": ["blob"]}


async def test_tracked_run_records_success_failure_and_cancellation(db: Database) -> None:
    kind = _kind()
    async with jobs.tracked_run(db.sessionmaker, kind, RunTrigger.MANUAL) as result:
        result["rows"] = 3
    run_id = uuid.UUID(result["run_id"])
    run = await _run(db, run_id)
    assert run.status == "succeeded" and run.result == {"rows": 3}

    with pytest.raises(KeyError):
        async with jobs.tracked_run(db.sessionmaker, kind, RunTrigger.MANUAL) as failing:
            raise KeyError("missing")
    assert (await _run(db, uuid.UUID(failing["run_id"]))).status == "failed"

    started = asyncio.Event()
    holder: dict[str, str] = {}

    async def long_job() -> None:
        async with jobs.tracked_run(db.sessionmaker, kind, RunTrigger.SCHEDULE) as res:
            holder.update(res)
            started.set()
            await asyncio.sleep(3600)

    task = asyncio.create_task(long_job())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    cancelled = await _run(db, uuid.UUID(holder["run_id"]))
    assert cancelled.status == "interrupted"
    # The kind is free again after cancellation.
    async with jobs.tracked_run(db.sessionmaker, kind, RunTrigger.MANUAL):
        pass


async def test_stale_runs_are_recovered_and_worker_runs_interrupted(db: Database) -> None:
    stale = await jobs.start_run(db.sessionmaker, _kind(), RunTrigger.SCHEDULE, worker_id="dead")
    fresh = await jobs.start_run(db.sessionmaker, _kind(), RunTrigger.SCHEDULE, worker_id="w1")
    async with db.sessionmaker() as s:
        await s.execute(
            update(JobRun)
            .where(JobRun.id == stale)
            .values(heartbeat_at=datetime.now(UTC) - timedelta(hours=1))
        )
        await s.commit()
    await jobs.recover_stale_runs(db.sessionmaker)
    assert (await _run(db, stale)).status == "interrupted"
    assert (await _run(db, fresh)).status == "running"
    assert "run.interrupted" in await _events(db, stale)

    assert await jobs.interrupt_worker_runs(db.sessionmaker, "w1") == 1
    assert (await _run(db, fresh)).status == "interrupted"


async def test_worker_heartbeat_upsert_and_stop(db: Database) -> None:
    worker_id = f"host:1:{uuid.uuid4().hex[:8]}"
    started = datetime.now(UTC)
    await jobs.worker_beat(
        db.sessionmaker, worker_id, hostname="host", version="t", started_at=started
    )
    run_id = await jobs.start_run(db.sessionmaker, _kind(), RunTrigger.MANUAL, worker_id=worker_id)
    await jobs.worker_beat(
        db.sessionmaker, worker_id, hostname="host", version="t", started_at=started
    )
    async with db.sessionmaker() as s:
        beat = await s.get(WorkerHeartbeat, worker_id)
        assert beat is not None and beat.active_jobs == 1 and beat.stopped_at is None
    await jobs.finish_run(db.sessionmaker, run_id, RunStatus.SUCCEEDED)
    await jobs.worker_stopped(db.sessionmaker, worker_id)
    async with db.sessionmaker() as s:
        beat = await s.get(WorkerHeartbeat, worker_id)
        assert beat is not None and beat.stopped_at is not None and beat.active_jobs == 0
        await s.execute(delete(WorkerHeartbeat).where(WorkerHeartbeat.worker_id == worker_id))
        await s.commit()


async def test_prune_events_keeps_recent(db: Database) -> None:
    run_id = await jobs.start_run(db.sessionmaker, _kind(), RunTrigger.MANUAL)
    async with db.sessionmaker() as s:
        s.add(
            JobEvent(
                level="info",
                component="test",
                event="old",
                run_id=run_id,
                details={},
                ts=datetime.now(UTC) - timedelta(days=60),
            )
        )
        await s.commit()
    assert await jobs.prune_events(db.sessionmaker) >= 1
    assert await _events(db, run_id) == ["run.started"]
    await jobs.finish_run(db.sessionmaker, run_id, RunStatus.SKIPPED)
