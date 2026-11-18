"""arq worker: import processing plus housekeeping crons.

Run: ``arq eduintel.worker.WorkerSettings``
"""

from __future__ import annotations

import logging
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
from eduintel.modules.ingestion.queue import PROCESS_IMPORT, TRAIN_MODEL, ArqJobQueue
from eduintel.modules.ingestion.storage import build_object_store
from eduintel.modules.ml.models import ModelVersion
from eduintel.modules.ml.service import TrainingDeps, train_model
from eduintel.modules.sync.runner import run_configured
from eduintel.modules.warehouse.gold import get_async_client

logger = logging.getLogger("eduintel.worker")
TRAINING_DEFER_SECONDS = 600
TRAINING_MAX_DEFERRALS = 36  # up to 6 hours of backups before a training job gives up
_settings = get_settings()


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging(_settings.log_level)
    init_sentry(_settings, "worker")
    if _settings.metrics_enabled:
        start_http_server(9101)  # scraped by Prometheus on the private network
    db = Database(_settings.database_url.get_secret_value())
    ctx["db"] = db
    ctx["queue"] = ArqJobQueue(_settings.redis_url.get_secret_value())
    ctx["deps"] = PipelineDeps(
        settings=_settings,
        sessionmaker=db.sessionmaker,
        store=build_object_store(_settings),
        clickhouse=await get_async_client(_settings),
    )


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["queue"].close()
    await ctx["db"].dispose()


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


async def sync_eduexport(ctx: dict[str, Any]) -> None:
    """Pull the configured eduexport source (no-op unless EI_EDUEXPORT_* is set)."""
    if not _settings.eduexport_enabled:
        return
    try:
        results = await run_configured(ctx["deps"])
        logger.info("eduexport sync finished", extra={"results": results})
    except Exception:
        logger.exception("eduexport sync failed")


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        func(process_import_task, name=PROCESS_IMPORT),
        func(train_model_task, name=TRAIN_MODEL, max_tries=TRAINING_MAX_DEFERRALS),
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(sweep_pending, minute=set(range(0, 60, 2)), run_at_startup=True),
        cron(mark_expired_files, hour={3}, minute={15}),
        cron(
            sync_eduexport,
            hour=set(range(0, 24, _settings.eduexport_interval_hours)),
            minute={30},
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
