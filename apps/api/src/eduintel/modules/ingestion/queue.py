"""Job queue boundary. The queue carries only job IDs; PostgreSQL holds job state (ADR-0010)."""

from __future__ import annotations

import uuid
from typing import Protocol

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

PROCESS_IMPORT = "process_import"


class JobQueue(Protocol):
    async def enqueue_import(self, job_id: uuid.UUID) -> None: ...


class ArqJobQueue:
    def __init__(self, redis_url: str) -> None:
        self._settings = RedisSettings.from_dsn(redis_url)
        self._pool: ArqRedis | None = None

    async def enqueue_import(self, job_id: uuid.UUID) -> None:
        if self._pool is None:
            self._pool = await create_pool(self._settings)
        # Deterministic arq job id: enqueueing the same import twice is a no-op.
        await self._pool.enqueue_job(PROCESS_IMPORT, str(job_id), _job_id=f"import:{job_id}")

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.aclose()
