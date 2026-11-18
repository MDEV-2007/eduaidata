"""Backup lock: ML training sees a running backup and defers (extratask.md §17)."""

from __future__ import annotations

from eduintel.core import locks
from eduintel.core.config import Settings
from eduintel.core.db import Database


async def test_backup_lock_is_visible_to_other_sessions(settings: Settings, db: Database) -> None:
    async with db.sessionmaker() as session:
        assert await locks.backup_running(session) is False
    async with (
        locks.backup_lock(settings.database_url.get_secret_value()),
        db.sessionmaker() as session,
    ):
        assert await locks.backup_running(session) is True
    async with db.sessionmaker() as session:
        assert await locks.backup_running(session) is False


async def test_latest_model_deployment_query_runs(settings: Settings, db: Database) -> None:
    """Guards the table name used by the backup container's model-release check (§14.1)."""
    from eduintel.backup.service import latest_model_deployment  # noqa: PLC0415

    value = await latest_model_deployment(settings)
    assert value is None or value.tzinfo is not None
