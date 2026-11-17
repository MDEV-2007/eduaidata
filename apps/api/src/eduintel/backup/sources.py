"""Consistent dumps of every data store into a staging directory.

PostgreSQL: ``pg_dump -Fc -Z0`` (single consistent snapshot; zstd compresses later).
ClickHouse: native ``BACKUP`` of silver, gold and meta (bronze is 30-day quarantine and
is excluded so backups never outlive its retention). Model artifacts: object store
``models/`` prefix. Record counts are captured for post-restore verification.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from sqlalchemy.engine import make_url

from eduintel.core.config import Settings
from eduintel.modules.ingestion.storage import build_object_store
from eduintel.modules.warehouse import clickhouse

CH_DATABASES = ("ei_silver", "ei_gold", "ei_meta")
PG_COUNT_TABLES = (
    "users",
    "organizations",
    "audit_logs",
    "data_sources",
    "data_contracts",
    "import_jobs",
    "datasets",
    "dataset_versions",
    "ml_model_versions",
    "research_analyses",
    "api_keys",
)


def _pg_connection(settings: Settings) -> tuple[dict[str, str], list[str]]:
    url = make_url(settings.database_url.get_secret_value())
    env = {**os.environ, "PGPASSWORD": url.password or ""}
    args = ["-h", url.host or "localhost", "-p", str(url.port or 5432), "-U", url.username or ""]
    return env, [*args, "-d", url.database or ""]


def dump_postgres(settings: Settings, target: Path) -> None:
    env, conn = _pg_connection(settings)
    subprocess.run(
        ["pg_dump", *conn, "--format=custom", "--compress=0", f"--file={target}"],
        env=env,
        check=True,
        capture_output=True,
        timeout=6 * 3600,
    )


def postgres_counts(settings: Settings) -> dict[str, int]:
    env, conn = _pg_connection(settings)
    query = " UNION ALL ".join(f"SELECT '{t}', count(*) FROM {t}" for t in PG_COUNT_TABLES)
    out = subprocess.run(
        ["psql", *conn, "-qAt", "-F", "\t", "-c", query],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=600,
    ).stdout
    return {line.split("\t")[0]: int(line.split("\t")[1]) for line in out.splitlines() if line}


def postgres_version(settings: Settings) -> str:
    env, conn = _pg_connection(settings)
    return subprocess.run(
        ["psql", *conn, "-qAt", "-c", "SHOW server_version"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout.strip()


def backup_clickhouse(
    settings: Settings, ch_root: Path, backup_id: str, target: Path
) -> dict[str, Any]:
    """Run BACKUP on the server (writes to its /backups == ``ch_root``), then move the
    result into staging. Returns versions and per-table counts."""
    client = clickhouse.get_client(settings)
    try:
        databases = ", ".join(f"DATABASE {db}" for db in CH_DATABASES)
        client.command(f"BACKUP {databases} TO File('{backup_id}/')")
        counts = {
            f"{db}.{name}": int(rows)
            for db, name, rows in client.query(
                "SELECT database, table, sum(rows) FROM system.parts WHERE active AND "
                "database IN ('ei_silver', 'ei_gold', 'ei_meta') GROUP BY database, table"
            ).result_rows
        }
        version = str(client.command("SELECT version()"))
    finally:
        client.close()
    shutil.move(str(ch_root / backup_id), str(target))
    return {"version": version, "part_row_counts": counts}


async def copy_artifacts(settings: Settings, target: Path) -> int:
    store = build_object_store(settings)
    keys = await store.list_keys("models/")
    for key in keys:
        path = target / key
        path.parent.mkdir(parents=True, exist_ok=True)
        await store.download(key, path)
    return len(keys)
