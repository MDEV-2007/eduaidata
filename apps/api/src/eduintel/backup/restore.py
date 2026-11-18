"""Restore from verified chunks (docs/RESTORE_PROCEDURES.md).

``scratch`` restores beside live data (PostgreSQL ``restore_check``, ClickHouse
``restore_ei_*``), compares row counts with those recorded at backup time, and drops
the copies. ``replace`` overwrites live data and must be preceded by a verified
pre-restore backup and explicit confirmation (enforced by the CLI).
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Literal

from eduintel.backup import archive, sources
from eduintel.backup.registry import Registry, now
from eduintel.backup.service import keyring, paths
from eduintel.core.config import Settings
from eduintel.modules.ingestion.storage import build_object_store
from eduintel.modules.warehouse import clickhouse

SCRATCH_PG = "restore_check"


class RestoreError(RuntimeError):
    pass


def _psql(settings: Settings, sql: str, database: str | None = None) -> str:
    env, conn = sources._pg_connection(settings)
    if database:
        conn = [*conn[:-1], database]
    return subprocess.run(
        ["psql", *conn, "-v", "ON_ERROR_STOP=1", "-qAt", "-F", "\t", "-c", sql],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=3600,
    ).stdout


def _pg_restore(settings: Settings, dump: Path, database: str, *, clean: bool) -> None:
    env, conn = sources._pg_connection(settings)
    conn = [*conn[:-1], database]
    args = ["pg_restore", *conn, "--no-owner", "--exit-on-error"]
    if clean:
        args += ["--clean", "--if-exists"]
    subprocess.run([*args, str(dump)], env=env, check=True, capture_output=True, timeout=6 * 3600)


def _verify_inner(data_dir: Path) -> dict[str, Any]:
    inner: dict[str, Any] = json.loads((data_dir / "manifest.json").read_text())
    for name, meta in inner["files"].items():
        path = data_dir / name
        if not path.exists() or archive.sha256_file(path) != meta["sha256"]:
            raise RestoreError(f"file failed manifest verification: {name}")
    return inner


def _restore_clickhouse(settings: Settings, ch_dir_name: str, rename: bool) -> dict[str, int]:
    client = clickhouse.get_client(settings)
    try:
        prefix = "restore_" if rename else ""
        for db in sources.CH_DATABASES:
            client.command(f"DROP DATABASE IF EXISTS {prefix}{db} SYNC")
        targets = ", ".join(
            f"DATABASE {db}" + (f" AS {prefix}{db}" if rename else "")
            for db in sources.CH_DATABASES
        )
        client.command(f"RESTORE {targets} FROM File('{ch_dir_name}/')")
        names = ", ".join(f"'{prefix}{db}'" for db in sources.CH_DATABASES)
        rows = client.query(
            f"SELECT database, table, sum(rows) FROM system.parts WHERE active AND "
            f"database IN ({names}) GROUP BY database, table"
        ).result_rows
        counts = {f"{db.removeprefix(prefix)}.{table}": int(n) for db, table, n in rows}
        if rename:
            for db in sources.CH_DATABASES:
                client.command(f"DROP DATABASE IF EXISTS {prefix}{db} SYNC")
        return counts
    finally:
        client.close()


def _compare(expected: dict[str, int], actual: dict[str, int], label: str) -> list[str]:
    return [
        f"{label}.{name}: expected {count}, restored {actual.get(name)}"
        for name, count in sorted(expected.items())
        if actual.get(name) != count
    ]


async def restore(
    settings: Settings, backup_id: str, mode: Literal["scratch", "replace"]
) -> dict[str, Any]:
    p = paths(settings)
    reg = Registry(p.registry)
    backup = reg.get(backup_id)
    if backup is None:
        raise RestoreError(f"unknown backup {backup_id}")
    chunks = reg.chunks(backup_id)
    work = p.restore(backup_id)
    ch_dir_name = f"restore-{backup_id}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        assembled = await asyncio.to_thread(
            archive.reassemble,
            p.archive_dir(backup_id),
            backup_id,
            chunks,
            backup["archive_sha256"],
            work / "archive.eibk",
        )
        data = work / "data"
        await asyncio.to_thread(archive.extract, assembled, keyring(settings), data)
        assembled.unlink()
        inner = await asyncio.to_thread(_verify_inner, data)
        shutil.move(str(data / "clickhouse"), str(p.clickhouse / ch_dir_name))

        if mode == "scratch":
            await asyncio.to_thread(
                _psql, settings, f"DROP DATABASE IF EXISTS {SCRATCH_PG}", "postgres"
            )
            await asyncio.to_thread(_psql, settings, f"CREATE DATABASE {SCRATCH_PG}", "postgres")
            try:
                await asyncio.to_thread(
                    _pg_restore, settings, data / "postgres.dump", SCRATCH_PG, clean=False
                )
                query = " UNION ALL ".join(
                    f"SELECT '{t}', count(*) FROM {t}" for t in sources.PG_COUNT_TABLES
                )
                out = await asyncio.to_thread(_psql, settings, query, SCRATCH_PG)
                pg_counts = {
                    ln.split("\t")[0]: int(ln.split("\t")[1]) for ln in out.splitlines() if ln
                }
            finally:
                await asyncio.to_thread(
                    _psql, settings, f"DROP DATABASE IF EXISTS {SCRATCH_PG}", "postgres"
                )
            ch_counts = await asyncio.to_thread(_restore_clickhouse, settings, ch_dir_name, True)
        else:
            _, conn = sources._pg_connection(settings)
            await asyncio.to_thread(
                _pg_restore, settings, data / "postgres.dump", conn[-1], clean=True
            )
            pg_counts = inner["postgres"]["row_counts"]  # verified below by re-count
            ch_counts = await asyncio.to_thread(_restore_clickhouse, settings, ch_dir_name, False)
            store = build_object_store(settings)
            artifacts = data / "artifacts"
            for path in sorted(artifacts.rglob("*")) if artifacts.exists() else []:
                if path.is_file():
                    await store.put_file(path.relative_to(artifacts).as_posix(), path)
            pg_counts = await asyncio.to_thread(sources.postgres_counts, settings)

        problems = _compare(inner["postgres"]["row_counts"], pg_counts, "postgres") + _compare(
            inner["clickhouse"]["part_row_counts"], ch_counts, "clickhouse"
        )
        if problems:
            raise RestoreError("row counts differ: " + "; ".join(problems[:10]))
        reg.update(backup_id, restore_tested_at=now())
        return {
            "backup_id": backup_id,
            "mode": mode,
            "postgres_tables": len(pg_counts),
            "clickhouse_tables": len(ch_counts),
            "clickhouse_rows": sum(ch_counts.values()),
            "artifacts": inner["artifacts"],
            "result": "passed",
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(p.clickhouse / ch_dir_name, ignore_errors=True)
