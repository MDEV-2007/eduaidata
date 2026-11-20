"""Job queue boundary. The queue carries only job IDs; PostgreSQL holds job state (ADR-0010)."""

from __future__ import annotations

import uuid
from typing import Protocol

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from arq.constants import result_key_prefix

PROCESS_IMPORT = "process_import"
TRAIN_MODEL = "train_model"
RUN_SCHEDULED = "run_scheduled"


class JobQueue(Protocol):
    async def enqueue_import(self, job_id: uuid.UUID) -> None: ...
    async def enqueue_training(self, model_version_id: uuid.UUID) -> None: ...
    async def enqueue_scheduled(self, run_id: uuid.UUID) -> None: ...


class ArqJobQueue:
    def __init__(self, redis_url: str) -> None:
        self._settings = RedisSettings.from_dsn(redis_url)
        self._pool: ArqRedis | None = None

    async def enqueue_import(self, job_id: uuid.UUID) -> None:
        if self._pool is None:
            self._pool = await create_pool(self._settings)
        # Deterministic arq job id: enqueueing while the job is queued/running is a no-op.
        # A finished arq result would also block it, so drop that first (PostgreSQL holds
        # the real job state; the pipeline's claim step rejects duplicate runs).
        arq_id = f"import:{job_id}"
        await self._pool.delete(result_key_prefix + arq_id)
        await self._pool.enqueue_job(PROCESS_IMPORT, str(job_id), _job_id=arq_id)

    async def enqueue_training(self, model_version_id: uuid.UUID) -> None:
        if self._pool is None:
            self._pool = await create_pool(self._settings)
        arq_id = f"train:{model_version_id}"
        await self._pool.delete(result_key_prefix + arq_id)
        await self._pool.enqueue_job(TRAIN_MODEL, str(model_version_id), _job_id=arq_id)

    async def enqueue_scheduled(self, run_id: uuid.UUID) -> None:
        """A queued ``job_runs`` row (manual scheduler run); the worker claims it by id."""
        if self._pool is None:
            self._pool = await create_pool(self._settings)
        await self._pool.enqueue_job(RUN_SCHEDULED, str(run_id), _job_id=f"scheduled:{run_id}")

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.aclose()
