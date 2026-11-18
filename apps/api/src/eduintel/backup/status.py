"""Backup status snapshot for the dashboard (extratask.md §15).

The backup container writes ``<backup root>/status/status.json`` on every scheduler tick.
Only that directory is mounted (read-only) into the API container, so the API never sees
archives, the registry or keys. The snapshot holds ids, sizes, statuses and timestamps:
no learner data, no secrets.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from typing import Any

from eduintel.backup import archival, external, service
from eduintel.backup.registry import BackupStatus, Registry
from eduintel.core.config import Settings

HISTORY = 30


def snapshot(
    settings: Settings, reg: Registry, last_run: dict[str, Any] | None = None
) -> dict[str, Any]:
    backups = reg.recent(limit=10_000)
    archived = [b for b in backups if b["status"] == BackupStatus.ARCHIVED.value]
    plan = archival.retention_plan(
        backups,
        daily=settings.telegram_keep_daily,
        weekly=settings.telegram_keep_weekly,
        monthly=settings.telegram_keep_monthly,
    )
    copies = {b["id"]: reg.copies(b["id"]) for b in backups[:HISTORY]}
    external_ids = [
        b["id"] for b in backups if any(c["destination"] == "external" for c in reg.copies(b["id"]))
    ]
    incomplete = [
        b["id"]
        for b in backups
        if b["status"] == BackupStatus.LOCAL_VERIFIED.value
        and any(c.telegram_message_id for c in reg.chunks(b["id"]))
    ]
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "storage": service.storage_report(settings),
        "last_run": last_run,
        "encryption": {"format": "EIBK/1 AES-256-GCM", "key_id": settings.backup_key_id},
        "telegram": {
            "enabled": settings.telegram_enabled,
            "archived_count": len(archived),
            "archived_bytes": sum(b["archive_size"] or 0 for b in archived),
            "latest": archived[0]["id"] if archived else None,
            "latest_at": archived[0]["created_at"] if archived else None,
            "incomplete": incomplete,
            "retention": {"keep": len(plan.keep), "beyond_target": plan.expired},
        },
        "external": {
            "configured": bool(settings.external_backup_dir),
            "connected": external.available(settings),
            "copies": len(external_ids),
            "latest": external_ids[0] if external_ids else None,
        },
        "history": [
            {
                "id": b["id"],
                "kind": b["kind"],
                "status": b["status"],
                "created_at": b["created_at"],
                "archive_size": b["archive_size"],
                "plain_size": b["plain_size"],
                "chunk_count": b["chunk_count"],
                "chunks_verified_remote": sum(
                    1 for c in reg.chunks(b["id"]) if c.verified_at and c.telegram_message_id
                ),
                "local": bool(b["local_present"]),
                "destinations": sorted(c["destination"] for c in copies.get(b["id"], [])),
                "restore_tested_at": b["restore_tested_at"],
                "error": (b["error"] or "")[:200] or None,
            }
            for b in backups[:HISTORY]
        ],
    }


def write(settings: Settings, reg: Registry, last_run: dict[str, Any] | None = None) -> None:
    directory = service.paths(settings).root / "status"
    directory.mkdir(parents=True, exist_ok=True)
    data = json.dumps(snapshot(settings, reg, last_run), indent=2)
    tmp = directory / "status.json.tmp"
    with tmp.open("w", encoding="utf-8") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    tmp.replace(directory / "status.json")  # atomic: readers never see a partial file
