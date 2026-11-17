"""Alembic environment (async). Database URL comes from EI_DATABASE_URL, never alembic.ini."""

from __future__ import annotations

import asyncio

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from eduintel.core.config import get_settings
from eduintel.core.db import Base
from eduintel.modules.audit import models as _audit  # noqa: F401
from eduintel.modules.data_sources import models as _sources  # noqa: F401
from eduintel.modules.datasets import models as _datasets  # noqa: F401
from eduintel.modules.identity import models as _identity  # noqa: F401
from eduintel.modules.ingestion import models as _ingestion  # noqa: F401
from eduintel.modules.organizations import models as _organizations  # noqa: F401

target_metadata = Base.metadata


def _url() -> str:
    override = context.config.attributes.get("database_url")
    if isinstance(override, str):
        return override
    return get_settings().database_url.get_secret_value()


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    engine = create_async_engine(_url())
    async with engine.connect() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


if context.is_offline_mode():
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_run_async())
