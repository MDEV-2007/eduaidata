"""Cross-process coordination through PostgreSQL advisory locks.

The backup container holds ``BACKUP_LOCK`` for the whole backup run. ML training (worker)
checks it and defers itself, so a backup never competes with a training job for CPU,
RAM and disk (extratask.md §17: backup integrity first).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

BACKUP_LOCK = 0x45494B42  # "EIKB"


@asynccontextmanager
async def backup_lock(database_url: str) -> AsyncIterator[None]:
    """Hold the backup lock on a dedicated connection (released if the process dies)."""
    engine = create_async_engine(database_url, pool_size=1, max_overflow=0)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": BACKUP_LOCK})
            try:
                yield
            finally:
                await conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": BACKUP_LOCK})
    finally:
        await engine.dispose()


async def backup_running(session: AsyncSession) -> bool:
    got = await session.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": BACKUP_LOCK})
    if got:
        await session.scalar(text("SELECT pg_advisory_unlock(:k)"), {"k": BACKUP_LOCK})
    return not got
