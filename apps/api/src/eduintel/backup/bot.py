"""Telegram bot commands and notifications for backups (extratask.md §12.4, §15).

Commands are accepted only in a private chat with the bot and only from user ids listed
in ``EI_TELEGRAM_ADMIN_IDS``; everything else is ignored. Messages carry backup ids,
sizes and statuses only - never learner data, keys or tokens.

``/restore`` runs a scratch restore drill (live data untouched) after a second,
explicit confirmation. Replacing live data is deliberately not available from Telegram:
it requires the CLI flag ``--i-understand-this-overwrites-live-data`` on the machine.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from eduintel.backup import archival, external, restore, service
from eduintel.backup.registry import Registry
from eduintel.backup.telegram import TelegramClient, TelegramError
from eduintel.core.config import Settings

logger = logging.getLogger(__name__)
CONFIRM_SECONDS = 300
HELP = (
    "EduIntelligence backup bot\n"
    "/backup - run a backup now and archive it here\n"
    "/status - storage and backup status\n"
    "/history - recent backups\n"
    "/restore <backup_id> - scratch restore drill (live data is not changed)\n"
    "/help - this list"
)


def human(size: int | None) -> str:
    if size is None:
        return "-"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GB"


class Notifier:
    """Sends short operational messages to the admins (or the channel when no admin is
    configured). Repeated messages with the same key are sent at most every 6 hours."""

    def __init__(self, settings: Settings, client: TelegramClient | None) -> None:
        self.client = client
        self.targets: list[str | int] = list(settings.telegram_admins) or (
            [settings.telegram_chat_id] if settings.telegram_chat_id else []
        )
        self._last: dict[str, float] = {}

    async def send(self, text: str, *, key: str | None = None, every: float = 6 * 3600) -> None:
        if self.client is None:
            return
        if key is not None:
            if time.monotonic() - self._last.get(key, -every) < every:
                return
            self._last[key] = time.monotonic()
        for target in self.targets:
            try:
                await self.client.send_message(target, text)
            except TelegramError as exc:
                logger.warning("notification failed", extra={"error": str(exc)})


def status_text(settings: Settings, reg: Registry) -> str:
    report = service.storage_report(settings)
    disk = report["disk"]
    plan = archival.retention_plan(
        reg.recent(limit=10_000),
        daily=settings.telegram_keep_daily,
        weekly=settings.telegram_keep_weekly,
        monthly=settings.telegram_keep_monthly,
    )
    return "\n".join(
        [
            f"Disk: {disk['level']}, {human(disk['free_bytes'])} free "
            f"of {human(disk['total_bytes'])}",
            f"Local backups: {human(report['local_backups_bytes'])}",
            f"Latest verified: {report['latest_verified'] or '-'}",
            f"Latest archived (Telegram): {report['latest_archived'] or '-'}",
            f"Pending upload: {', '.join(report['pending_upload']) or 'none'}",
            f"External disk: {external_text(settings, reg)}",
            f"Failed: {len(report['failed'])}",
            f"Last restore drill: {report['restore_tested'] or 'never'}",
            f"Telegram retention: {len(plan.keep)} kept, {len(plan.expired)} beyond target",
        ]
    )


def external_text(settings: Settings, reg: Registry) -> str:
    if not settings.external_backup_dir:
        return "not configured"
    if not external.available(settings):
        return "not connected"
    copies = [
        b
        for b in reg.recent(limit=500)
        if any(c["destination"] == "external" for c in reg.copies(b["id"]))
    ]
    return f"connected, {len(copies)} backups, latest {copies[0]['id'] if copies else '-'}"


def history_text(reg: Registry, limit: int = 10) -> str:
    rows = reg.recent(limit=limit)
    if not rows:
        return "No backups yet."
    return "\n".join(
        f"{b['id']} {b['status']} {human(b['archive_size'])} "
        f"chunks={b['chunk_count'] or '-'} drill={'yes' if b['restore_tested_at'] else 'no'}"
        for b in rows
    )


class Bot:
    def __init__(
        self,
        settings: Settings,
        client: TelegramClient,
        notifier: Notifier,
        lock: asyncio.Lock,
        backup_and_archive: Callable[[str], Awaitable[dict[str, Any]]],
    ) -> None:
        self.settings = settings
        self.client = client
        self.notifier = notifier
        self.lock = lock
        self.backup_and_archive = backup_and_archive
        self.reg = service.registry(settings)
        self._pending_restore: dict[int, tuple[str, float]] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def authorized(self, message: dict[str, Any]) -> bool:
        chat = message.get("chat", {})
        sender = message.get("from", {})
        return chat.get("type") == "private" and sender.get("id") in self.settings.telegram_admins

    async def handle(self, message: dict[str, Any]) -> str | None:  # noqa: PLR0911
        text = (message.get("text") or "").strip()
        if not text.startswith("/") or not self.authorized(message):
            return None
        command, *args = text.split()
        command = command.split("@")[0].lower()
        if command in ("/help", "/start"):
            return HELP
        if command == "/status":
            return status_text(self.settings, self.reg)
        if command == "/history":
            return history_text(self.reg)
        if command == "/backup":
            if self.lock.locked():
                return "A backup or restore is already running."
            self._spawn(self._run_backup())
            return "Backup started. I will report when it is archived."
        if command == "/restore":
            return await self._restore(message["from"]["id"], args)
        return "Unknown command.\n" + HELP

    async def _run_backup(self) -> None:
        try:
            result = await self.backup_and_archive("manual")
            await self.notifier.send(
                f"Manual backup {result['backup_id']} archived: {result['chunks']} chunks."
            )
        except Exception as exc:
            await self.notifier.send(f"Manual backup failed: {type(exc).__name__}: {exc}"[:500])

    async def _restore(self, user_id: int, args: list[str]) -> str:
        if not args:
            return "Usage: /restore <backup_id>. Runs a scratch drill; live data is not changed."
        backup_id = args[0]
        if self.reg.get(backup_id) is None:
            return f"Unknown backup {backup_id}."
        pending = self._pending_restore.get(user_id)
        confirmed = (
            len(args) > 1
            and args[1] == "confirm"
            and pending is not None
            and pending[0] == backup_id
            and time.monotonic() - pending[1] < CONFIRM_SECONDS
        )
        if not confirmed:
            self._pending_restore[user_id] = (backup_id, time.monotonic())
            return (
                f"Restore drill for {backup_id}: downloads the backup from Telegram if it is "
                "not on disk, restores it into scratch databases, compares row counts and "
                "drops the copies. Live data is NOT changed.\n"
                f"To continue send within 5 minutes:\n/restore {backup_id} confirm"
            )
        self._pending_restore.pop(user_id, None)
        if self.lock.locked():
            return "A backup or restore is already running."
        self._spawn(self._run_restore(backup_id))
        return f"Restore drill for {backup_id} started."

    async def _run_restore(self, backup_id: str) -> None:
        try:
            async with self.lock:
                backup = self.reg.get(backup_id)
                if backup and not backup["local_present"]:
                    await archival.fetch_backup(self.settings, self.client, self.reg, backup_id)
                result = await restore.restore(self.settings, backup_id, "scratch")
            await self.notifier.send(
                f"Restore drill {backup_id}: {result['result']} "
                f"({result['postgres_tables']} PostgreSQL tables, "
                f"{result['clickhouse_tables']} ClickHouse tables, row counts matched)."
            )
        except Exception as exc:
            await self.notifier.send(f"Restore drill {backup_id} FAILED: {exc}"[:500])

    async def run(self) -> None:
        offset: int | None = None
        while True:
            try:
                updates = await self.client.get_updates(offset)
            except TelegramError as exc:
                logger.warning("getUpdates failed", extra={"error": str(exc)})
                await asyncio.sleep(30)
                continue
            for update in updates:
                offset = update["update_id"] + 1
                message = update.get("message")
                if not message:
                    continue
                try:
                    reply = await self.handle(message)
                    if reply:
                        await self.client.send_message(message["chat"]["id"], reply)
                except Exception:
                    logger.exception("bot command failed")
