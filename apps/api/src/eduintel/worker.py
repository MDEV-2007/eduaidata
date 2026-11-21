"""arq worker: import processing plus housekeeping crons.

Run: ``arq eduintel.worker.WorkerSettings``
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

from arq import Retry, cron
from arq.connections import RedisSettings
from arq.worker import func
from prometheus_client import start_http_server
from sqlalchemy import or_, select

from eduintel import models as _models  # noqa: F401  (register all tables)
from eduintel.core.config import get_settings
from eduintel.core.db import Database
from eduintel.core.locks import backup_running
from eduintel.core.logging import configure_logging
from eduintel.core.observability import IMPORT_DURATION, TRAINING_RUNS, init_sentry
from eduintel.modules.ingestion.models import ImportJob, JobStatus
from eduintel.modules.ingestion.pipeline import STALE_PROCESSING, PipelineDeps, process_import
from eduintel.modules.ingestion.queue import PROCESS_IMPORT, RUN_SCHEDULED, TRAIN_MODEL, ArqJobQueue
from eduintel.modules.ingestion.storage import build_object_store
from eduintel.modules.jobs import service as jobs
from eduintel.modules.jobs.models import RunTrigger
from eduintel.modules.ml.models import ModelVersion
from eduintel.modules.ml.service import TrainingDeps, train_model
from eduintel.modules.scheduler import service as scheduler
from eduintel.modules.sync.engine import Progress
from eduintel.modules.sync.runner import run_configured
from eduintel.modules.warehouse.gold import get_async_client

logger = logging.getLogger("eduintel.worker")
TRAINING_DEFER_SECONDS = 600
TRAINING_MAX_DEFERRALS = 36  # up to 6 hours of backups before a training job gives up
HEARTBEAT_SECONDS = 60
_settings = get_settings()


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging(_settings.log_level)
    init_sentry(_settings, "worker")
    if _settings.metrics_enabled:
        start_http_server(9101)  # scraped by Prometheus on the private network
    try:
        await _open_resources(ctx)
    except BaseException:
        # arq does not call on_shutdown when on_startup fails: release what was opened.
        await _close_resources(ctx)
        raise


async def _open_resources(ctx: dict[str, Any]) -> None:
    db = Database(_settings.database_url.get_secret_value())
    ctx["db"] = db
    ctx["queue"] = ArqJobQueue(_settings.redis_url.get_secret_value())
    ctx["deps"] = PipelineDeps(
        settings=_settings,
        sessionmaker=db.sessionmaker,
        store=build_object_store(_settings),
        clickhouse=await get_async_client(_settings),
    )
    # Identity for heartbeats and run ownership; one per worker process.
    ctx["worker_id"] = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    ctx["worker_started_at"] = datetime.now(UTC)
    await worker_heartbeat(ctx)
    # Per-process loop, not an arq cron: unique crons run on one worker only, and
    # every worker process must report its own liveness.
    ctx["heartbeat_task"] = asyncio.create_task(_heartbeat_loop(ctx))
    recovered = await jobs.recover_stale_runs(db.sessionmaker)
    await jobs.record_event(
        db.sessionmaker,
        "info",
        "worker",
        "worker.started",
        details={
            "worker_id": ctx["worker_id"],
            "version": _settings.code_version,
            "recovered_runs": recovered,
        },
    )


async def shutdown(ctx: dict[str, Any]) -> None:
    if "worker_id" in ctx and "db" in ctx:
        sessionmaker = ctx["db"].sessionmaker
        try:
            interrupted = await jobs.interrupt_worker_runs(sessionmaker, ctx["worker_id"])
            await jobs.worker_stopped(sessionmaker, ctx["worker_id"])
            await jobs.record_event(
                sessionmaker,
                "info",
                "worker",
                "worker.stopped",
                details={"worker_id": ctx["worker_id"], "interrupted_runs": interrupted},
            )
        except Exception:
            logger.exception("worker shutdown bookkeeping failed")
    await _close_resources(ctx)


async def _close_resources(ctx: dict[str, Any]) -> None:
    """Close everything startup opened, each step independent of the others' failures."""
    task = ctx.pop("heartbeat_task", None)
    if task is not None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
    deps = ctx.get("deps")
    closers: list[tuple[str, Any]] = [
        ("clickhouse", getattr(deps, "clickhouse", None)),
        ("queue", ctx.get("queue")),
    ]
    for name, resource in closers:
        if resource is None:
            continue
        try:
            await resource.close()
        except Exception:
            logger.exception("worker shutdown: closing %s failed", name)
    db = ctx.get("db")
    if db is not None:
        try:
            await db.dispose()
        except Exception:
            logger.exception("worker shutdown: disposing database failed")


async def process_import_task(ctx: dict[str, Any], job_id: str) -> None:
    started = time.perf_counter()
    await process_import(ctx["deps"], uuid.UUID(job_id))
    async with ctx["db"].sessionmaker() as session:
        status = await session.scalar(
            select(ImportJob.status).where(ImportJob.id == uuid.UUID(job_id))
        )
    IMPORT_DURATION.labels(status=status or "unknown").observe(time.perf_counter() - started)


async def train_model_task(ctx: dict[str, Any], model_version_id: str) -> None:
    deps: PipelineDeps = ctx["deps"]
    async with ctx["db"].sessionmaker() as session:
        if await backup_running(session):  # backup integrity first (extratask.md §17)
            logger.info("training deferred: backup running", extra={"model": model_version_id})
            raise Retry(defer=TRAINING_DEFER_SECONDS)
    await train_model(
        TrainingDeps(deps.settings, deps.sessionmaker, deps.store, deps.clickhouse),
        uuid.UUID(model_version_id),
    )
    async with ctx["db"].sessionmaker() as session:
        row = (
            await session.execute(
                select(ModelVersion.task, ModelVersion.training_status).where(
                    ModelVersion.id == uuid.UUID(model_version_id)
                )
            )
        ).first()
    if row is not None:
        TRAINING_RUNS.labels(task=row[0], status=row[1]).inc()


async def sweep_pending(ctx: dict[str, Any]) -> None:
    """Re-enqueue jobs stuck in pending (API could not reach Redis) or in processing past
    the timeout (worker died mid-run)."""
    now = datetime.now(UTC)
    async with ctx["db"].sessionmaker() as session:
        ids = (
            await session.scalars(
                select(ImportJob.id)
                .where(
                    or_(
                        (ImportJob.status == JobStatus.PENDING.value)
                        & (ImportJob.created_at < now - timedelta(minutes=2)),
                        (ImportJob.status == JobStatus.PROCESSING.value)
                        & (ImportJob.started_at < now - STALE_PROCESSING),
                    )
                )
                .limit(100)
            )
        ).all()
    for job_id in ids:
        await ctx["queue"].enqueue_import(job_id)


async def mark_expired_files(ctx: dict[str, Any]) -> None:
    """Raw uploads expire after N days (bucket lifecycle / local delete); record it."""
    deps: PipelineDeps = ctx["deps"]
    cutoff = datetime.now(UTC) - timedelta(days=_settings.upload_retention_days)
    async with ctx["db"].sessionmaker() as session:
        jobs = (
            await session.scalars(
                select(ImportJob)
                .where(ImportJob.file_deleted_at.is_(None), ImportJob.created_at < cutoff)
                .limit(500)
            )
        ).all()
        for job in jobs:
            await deps.store.delete(job.file_key)
            job.file_deleted_at = datetime.now(UTC)
        await session.commit()
    if jobs:
        logger.info("expired uploads removed", extra={"count": len(jobs)})


async def worker_heartbeat(ctx: dict[str, Any]) -> None:
    """Liveness for the desktop app; also re-marks runs of dead workers as interrupted."""
    sessionmaker = ctx["db"].sessionmaker
    await jobs.worker_beat(
        sessionmaker,
        ctx["worker_id"],
        hostname=socket.gethostname(),
        version=_settings.code_version,
        started_at=ctx["worker_started_at"],
    )
    await jobs.recover_stale_runs(sessionmaker)


async def _heartbeat_loop(ctx: dict[str, Any]) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            await worker_heartbeat(ctx)
        except Exception:
            logger.warning("worker heartbeat failed", exc_info=True)


async def prune_job_events(ctx: dict[str, Any]) -> None:
    removed = await jobs.prune_events(ctx["db"].sessionmaker)
    if removed:
        logger.info("job events pruned", extra={"count": removed})


def _sync_runner(ctx: dict[str, Any]) -> scheduler.SyncRunner:
    async def run(progress: Progress) -> list[dict[str, Any]]:
        return await run_configured(ctx["deps"], progress)

    return run


async def scheduler_tick(ctx: dict[str, Any]) -> None:
    """Catch-up scheduler (docs/DESKTOP_ARCHITECTURE.md §3.4): runs the sync if it is due
    according to the persisted schedule. Disabled until enabled in the desktop app."""
    result = await scheduler.tick(
        ctx["db"].sessionmaker, _settings, _sync_runner(ctx), worker_id=ctx["worker_id"]
    )
    if result.outcome in ("ran", "blocked"):
        logger.info(
            "scheduler tick",
            extra={"outcome": result.outcome, "status": result.status, "run": str(result.run_id)},
        )


async def run_scheduled_task(ctx: dict[str, Any], run_id: str) -> None:
    """Manual run requested from the desktop app (a queued job_runs row)."""
    await scheduler.execute(
        ctx["db"].sessionmaker,
        _settings,
        _sync_runner(ctx),
        trigger=RunTrigger.MANUAL,
        worker_id=ctx["worker_id"],
        queued_run_id=uuid.UUID(run_id),
    )


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        func(process_import_task, name=PROCESS_IMPORT),
        func(train_model_task, name=TRAIN_MODEL, max_tries=TRAINING_MAX_DEFERRALS),
        func(run_scheduled_task, name=RUN_SCHEDULED, max_tries=1, timeout=6 * 3600),
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(sweep_pending, minute=set(range(0, 60, 2)), run_at_startup=True),
        cron(mark_expired_files, hour={3}, minute={15}),
        cron(prune_job_events, hour={3}, minute={45}),
        cron(
            scheduler_tick,
            minute=set(range(0, 60, 10)),
            run_at_startup=True,
            unique=True,
            timeout=6 * 3600,
        ),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(_settings.redis_url.get_secret_value())
    job_timeout = 3600
    max_tries = 3
    max_jobs = _settings.worker_max_jobs
    keep_result = 0  # allow re-enqueueing the same import id (sweep, retry)
