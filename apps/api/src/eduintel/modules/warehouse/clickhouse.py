"""ClickHouse client factory and versioned SQL migration runner.

Migrations are ``NNNN_name.sql`` files in ``migrations/``; statements are separated by
``;`` on its own line end. Applied migrations are tracked with a SHA-256 checksum; an
edited, already-applied migration aborts the run instead of silently diverging.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import clickhouse_connect

from eduintel.core.config import Settings

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_NAME_RE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
META_DB = "ei_meta"


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode()).hexdigest()

    def statements(self) -> list[str]:
        return [s.strip() for s in re.split(r";\s*(?:\n|$)", self.sql) if s.strip()]


class MigrationError(RuntimeError):
    pass


def get_client(settings: Settings) -> Any:
    return clickhouse_connect.get_client(
        host=settings.clickhouse_host,
        port=settings.clickhouse_port,
        username=settings.clickhouse_user,
        password=settings.clickhouse_password.get_secret_value(),
        secure=settings.clickhouse_secure,
        connect_timeout=5,
        send_receive_timeout=60,
    )


def load_migrations(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    migrations: list[Migration] = []
    for path in sorted(directory.glob("*.sql")):
        match = _NAME_RE.match(path.name)
        if not match:
            raise MigrationError(f"Invalid migration file name: {path.name}")
        migrations.append(Migration(int(match.group(1)), path.name, path.read_text("utf-8")))
    versions = [m.version for m in migrations]
    if len(versions) != len(set(versions)):
        raise MigrationError("Duplicate migration version")
    return migrations


def _ensure_meta(client: Any) -> None:
    client.command(f"CREATE DATABASE IF NOT EXISTS {META_DB}")
    client.command(
        f"""
        CREATE TABLE IF NOT EXISTS {META_DB}.schema_migrations (
            version UInt32,
            name String,
            checksum FixedString(64),
            applied_at DateTime64(3, 'UTC') DEFAULT now64(3)
        ) ENGINE = ReplacingMergeTree
        ORDER BY version
        """
    )


def applied_versions(client: Any) -> dict[int, str]:
    rows = client.query(
        f"SELECT version, checksum FROM {META_DB}.schema_migrations FINAL"  # noqa: S608 constant
    ).result_rows
    return {int(v): c.decode() if isinstance(c, bytes) else str(c) for v, c in rows}


def migrate(client: Any, migrations: list[Migration] | None = None) -> list[str]:
    """Apply pending migrations in order. Returns names applied. Idempotent."""
    _ensure_meta(client)
    migrations = load_migrations() if migrations is None else migrations
    applied = applied_versions(client)
    done: list[str] = []
    for migration in migrations:
        existing = applied.get(migration.version)
        if existing is not None:
            if existing != migration.checksum:
                raise MigrationError(f"Checksum mismatch for applied migration {migration.name}")
            continue
        for statement in migration.statements():
            client.command(statement)
        client.insert(
            f"{META_DB}.schema_migrations",
            [[migration.version, migration.name, migration.checksum]],
            column_names=["version", "name", "checksum"],
        )
        logger.info("clickhouse migration applied", extra={"migration": migration.name})
        done.append(migration.name)
    return done


def ping(settings: Settings) -> bool:
    try:
        client = get_client(settings)
        try:
            return bool(client.ping())
        finally:
            client.close()
    except Exception:
        logger.warning("clickhouse ping failed", exc_info=True)
        return False
