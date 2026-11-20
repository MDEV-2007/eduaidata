"""Backup and storage dashboard data (extratask.md §15). Platform admins only.

Combines live database figures with the snapshot the backup container writes
(``backup/status.py``); the API container only mounts that snapshot directory.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from sqlalchemy import text

from eduintel.api.deps import PrincipalDep, SessionDep, SettingsDep
from eduintel.core.errors import PermissionDeniedError
from eduintel.modules.analytics.router import ClickHouseDep
from eduintel.modules.identity.rbac import Permission

router = APIRouter(prefix="/operations", tags=["operations"])
STALE_AFTER = timedelta(minutes=45)  # scheduler ticks every 15 minutes


def read_backup_snapshot(path: Path) -> tuple[dict[str, Any] | None, bool]:
    try:
        data: dict[str, Any] = json.loads(path.read_text())
    except (OSError, ValueError):
        return None, True
    generated = datetime.fromisoformat(data["generated_at"])
    return data, datetime.now(UTC) - generated > STALE_AFTER


@router.get("/storage")
async def storage(
    principal: PrincipalDep, session: SessionDep, settings: SettingsDep, clickhouse: ClickHouseDep
) -> dict[str, Any]:
    if not principal.has(Permission.AUDIT_READ):
        raise PermissionDeniedError("Platform administrators only")
    databases: dict[str, Any] = {}
    try:
        size = await session.scalar(text("SELECT pg_database_size(current_database())"))
        databases["postgres"] = {"healthy": True, "bytes": int(size or 0)}
    except Exception:
        databases["postgres"] = {"healthy": False, "bytes": None}
    try:
        result = await clickhouse.query(
            "SELECT database, sum(bytes_on_disk) AS b, sum(rows) AS r FROM system.parts "
            "WHERE active AND startsWith(database, 'ei_') GROUP BY database ORDER BY database"
        )
        rows = list(result.named_results())
        databases["clickhouse"] = {
            "healthy": True,
            "bytes": sum(int(r["b"]) for r in rows),
            "by_database": {
                r["database"]: {"bytes": int(r["b"]), "rows": int(r["r"])} for r in rows
            },
        }
    except Exception:
        databases["clickhouse"] = {"healthy": False, "bytes": None, "by_database": {}}
    backup, stale = read_backup_snapshot(Path(settings.backup_status_file))
    return {"databases": databases, "backup": backup, "backup_status_stale": stale}
