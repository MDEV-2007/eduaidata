"""Backup scheduler for the ``backup`` container (``eduintel backup-scheduler``).

Catch-up semantics suit a laptop that is often off: on start and every 15 minutes it
checks the registry and runs whatever is overdue, rather than relying on a wall-clock
trigger that is missed while the machine sleeps.

- daily: last verified backup older than 24 h
- weekly: none of kind weekly in 7 days (replaces that day's daily)
- monthly: none of kind monthly in the current month (replaces weekly/daily)
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from eduintel.backup import service
from eduintel.backup.registry import Registry
from eduintel.backup.storage import InsufficientSpaceError
from eduintel.core.config import Settings

logger = logging.getLogger(__name__)
CHECK_SECONDS = 15 * 60


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def due_kind(reg: Registry, now: datetime) -> str | None:
    verified = [b for b in reg.recent(limit=500) if b["status"] in service.VERIFIED]

    def last(kinds: tuple[str, ...]) -> datetime | None:
        times = [_parse(b["created_at"]) for b in verified if b["kind"] in kinds]
        return max(times) if times else None

    monthly = last(("monthly",))
    if monthly is None or (monthly.year, monthly.month) != (now.year, now.month):
        return "monthly"
    weekly = last(("weekly", "monthly"))
    if weekly is None or now - weekly >= timedelta(days=7):
        return "weekly"
    any_backup = last(("daily", "weekly", "monthly", "manual"))
    if any_backup is None or now - any_backup >= timedelta(hours=24):
        return "daily"
    return None


async def run_forever(settings: Settings) -> None:
    reg = service.registry(settings)
    while True:
        kind = due_kind(reg, datetime.now(UTC))
        if kind:
            try:
                result = await service.run_backup(settings, kind)
                logger.info("scheduled backup done", extra=result)
            except InsufficientSpaceError as exc:
                logger.error("backup skipped: low disk space", extra={"error": str(exc)})
            except Exception:
                logger.exception("scheduled backup failed")
        await asyncio.sleep(CHECK_SECONDS)
