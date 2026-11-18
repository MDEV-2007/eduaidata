"""Backup scheduler for the ``backup`` container (``eduintel backup scheduler``).

Catch-up semantics suit a laptop that is often off: on start and every 15 minutes it
checks the registry and runs whatever is overdue, rather than relying on a wall-clock
trigger that is missed while the machine sleeps.

- daily: last verified backup older than 24 h
- weekly: none of kind weekly in 7 days (replaces that day's daily)
- monthly: none of kind monthly in the current month (replaces weekly/daily)

When Telegram is configured, every verified backup is archived (and interrupted uploads
resumed) on the same loop, the bot answers admin commands, and failures are notified.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from eduintel.backup import archival, external, service, status
from eduintel.backup.bot import Bot, Notifier
from eduintel.backup.registry import Registry
from eduintel.backup.storage import DiskLevel, InsufficientSpaceError
from eduintel.backup.telegram import TelegramClient, client_from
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


class Runner:
    def __init__(self, settings: Settings, client: TelegramClient | None) -> None:
        self.settings = settings
        self.client = client
        self.reg = service.registry(settings)
        self.lock = asyncio.Lock()
        self.notifier = Notifier(settings, client)
        self.last_run: dict[str, Any] | None = None

    async def backup_and_archive(self, kind: str) -> dict[str, Any]:
        async with self.lock:
            result = await service.run_backup(self.settings, kind)
            self.last_run = {
                "backup_id": result["backup_id"],
                "kind": kind,
                "seconds": result["seconds"],
                "ratio": result["ratio"],
                "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
            if self.client is not None:
                archived = await archival.archive_backup(
                    self.settings, self.client, self.reg, result["backup_id"]
                )
                result["chunks"] = archived["chunks"]
            return result

    async def _model_release_due(self) -> bool:
        try:
            deployed = await service.latest_model_deployment(self.settings)
        except Exception:
            logger.exception("could not read model deployments")
            return False
        if deployed is None:
            return False
        verified = [
            _parse(b["created_at"])
            for b in self.reg.recent(limit=50)
            if b["status"] in service.VERIFIED
        ]
        return not verified or max(verified) < deployed

    async def tick(self) -> None:
        kind = due_kind(self.reg, datetime.now(UTC))
        if kind is None and await self._model_release_due():
            kind = "model-release"
        if kind:
            try:
                result = await self.backup_and_archive(kind)
                logger.info("scheduled backup done", extra=result)
                await self.notifier.send(
                    f"Backup {result['backup_id']} ({kind}) verified"
                    + (" and archived" if self.client else "")
                    + f": {result['chunks']} chunks, ratio {result['ratio']}."
                )
            except InsufficientSpaceError as exc:
                logger.error("backup skipped: low disk space", extra={"error": str(exc)})
                await self.notifier.send(f"Backup skipped: {exc}", key="space")
            except Exception as exc:
                logger.exception("scheduled backup failed")
                await self.notifier.send(
                    f"Backup or upload FAILED: {type(exc).__name__}: {exc}"[:500], key="failed"
                )
        if self.client is not None and not self.lock.locked():
            try:
                async with self.lock:
                    resumed = await archival.archive_pending(self.settings, self.client, self.reg)
                for r in resumed:
                    await self.notifier.send(f"Resumed upload completed: {r['backup_id']}.")
            except Exception as exc:
                logger.exception("resuming uploads failed")
                await self.notifier.send(
                    f"Archive incomplete, will retry: {exc}"[:500], key="incomplete"
                )
        await self._external()
        await self._health()
        try:
            await asyncio.to_thread(status.write, self.settings, self.reg, self.last_run)
        except Exception:
            logger.exception("status snapshot failed")

    async def _external(self) -> None:
        if not self.settings.external_backup_dir:
            return
        if not external.available(self.settings):
            await self.notifier.send(
                "External backup disk is not connected; no physical off-site copy is being made.",
                key="external",
                every=24 * 3600,
            )
            return
        try:
            async with self.lock:
                copied = await asyncio.to_thread(external.copy_missing, self.settings, self.reg)
            for item in copied:
                if "backup_id" in item:
                    await self.notifier.send(f"External copy verified: {item['backup_id']}.")
        except Exception as exc:
            logger.exception("external copy failed")
            await self.notifier.send(f"External copy FAILED: {exc}"[:500], key="external-fail")

    async def _health(self) -> None:
        report = service.storage_report(self.settings)
        if report["disk"]["level"] == DiskLevel.CRITICAL.value:
            await self.notifier.send("Local disk space is critically low.", key="disk")
        if archival.overdue(self.reg, datetime.now(UTC)):
            await self.notifier.send("No verified backup in the last 48 hours.", key="overdue")

    async def loop(self) -> None:
        while True:
            await self.tick()
            await asyncio.sleep(CHECK_SECONDS)


async def run_forever(settings: Settings) -> None:
    client = client_from(settings) if settings.telegram_enabled else None
    runner = Runner(settings, client)
    tasks = [runner.loop()]
    if client is not None and settings.telegram_admins:
        bot = Bot(settings, client, runner.notifier, runner.lock, runner.backup_and_archive)
        tasks.append(bot.run())
    await asyncio.gather(*tasks)
