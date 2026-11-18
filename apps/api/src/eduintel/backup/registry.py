"""Backup registry: a SQLite file beside the backups, independent of PostgreSQL, so it
survives the loss of the databases it describes. A copy travels with every archive
destination (Telegram, external disk) to rebuild it on a new machine."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS backups (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL,
    app_version TEXT NOT NULL,
    archive_size INTEGER,
    archive_sha256 TEXT,
    plain_size INTEGER,
    chunk_size INTEGER,
    chunk_count INTEGER,
    key_id TEXT NOT NULL,
    manifest TEXT,
    local_present INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    verified_at TEXT,
    restore_tested_at TEXT
);
CREATE TABLE IF NOT EXISTS chunks (
    backup_id TEXT NOT NULL REFERENCES backups(id),
    idx INTEGER NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    telegram_message_id INTEGER,
    telegram_file_id TEXT,
    uploaded_at TEXT,
    verified_at TEXT,
    PRIMARY KEY (backup_id, idx)
);
CREATE TABLE IF NOT EXISTS copies (
    backup_id TEXT NOT NULL REFERENCES backups(id),
    destination TEXT NOT NULL,
    location TEXT NOT NULL,
    verified_at TEXT NOT NULL,
    PRIMARY KEY (backup_id, destination)
);
"""


class BackupStatus(StrEnum):
    CREATING = "creating"
    LOCAL_VERIFIED = "local_verified"  # chunks on disk, checksums verified
    ARCHIVED = "archived"  # every chunk uploaded and verified off-site
    FAILED = "failed"


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True, slots=True)
class Chunk:
    idx: int
    size: int
    sha256: str
    telegram_message_id: int | None = None
    telegram_file_id: str | None = None
    verified_at: str | None = None


class Registry:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA journal_mode = WAL")
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def create(self, backup_id: str, *, kind: str, app_version: str, key_id: str) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO backups (id, kind, created_at, status, app_version, key_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (backup_id, kind, now(), BackupStatus.CREATING.value, app_version, key_id),
            )

    def update(self, backup_id: str, **fields: Any) -> None:
        if not fields:
            return
        allowed = {
            "status",
            "archive_size",
            "archive_sha256",
            "plain_size",
            "chunk_size",
            "chunk_count",
            "manifest",
            "local_present",
            "error",
            "verified_at",
            "restore_tested_at",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"unknown registry fields {unknown}")
        values = [json.dumps(v) if k == "manifest" else v for k, v in fields.items()]
        assignments = ", ".join(f"{k} = ?" for k in fields)
        with self._connect() as db:
            db.execute(f"UPDATE backups SET {assignments} WHERE id = ?", (*values, backup_id))

    def set_chunks(self, backup_id: str, chunks: list[Chunk]) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM chunks WHERE backup_id = ?", (backup_id,))
            db.executemany(
                "INSERT INTO chunks (backup_id, idx, size, sha256) VALUES (?, ?, ?, ?)",
                [(backup_id, c.idx, c.size, c.sha256) for c in chunks],
            )

    def mark_uploaded(self, backup_id: str, idx: int, *, message_id: int, file_id: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE chunks SET telegram_message_id = ?, telegram_file_id = ?, uploaded_at = ? "
                "WHERE backup_id = ? AND idx = ?",
                (message_id, file_id, now(), backup_id, idx),
            )

    def mark_chunk_verified(self, backup_id: str, idx: int) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE chunks SET verified_at = ? WHERE backup_id = ? AND idx = ?",
                (now(), backup_id, idx),
            )

    def clear_upload(self, backup_id: str, idx: int) -> None:
        """Forget a remote chunk that failed verification so it is uploaded again."""
        with self._connect() as db:
            db.execute(
                "UPDATE chunks SET telegram_message_id = NULL, telegram_file_id = NULL, "
                "uploaded_at = NULL, verified_at = NULL WHERE backup_id = ? AND idx = ?",
                (backup_id, idx),
            )

    def import_backup(self, manifest: dict[str, Any], chunks: list[Chunk], status: str) -> None:
        """Register a backup from its off-site index (registry rebuild after data loss)."""
        backup_id = manifest["backup_id"]
        if self.get(backup_id) is not None:
            raise ValueError(f"backup {backup_id} is already registered")
        with self._connect() as db:
            db.execute(
                "INSERT INTO backups (id, kind, created_at, status, app_version, key_id, "
                "archive_size, archive_sha256, plain_size, chunk_size, chunk_count, manifest, "
                "local_present, verified_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
                (
                    backup_id,
                    manifest["kind"],
                    manifest["created_at"],
                    status,
                    manifest["app_version"],
                    manifest["encryption"]["key_id"],
                    manifest["archive_size"],
                    manifest["archive_sha256"],
                    manifest["plain_size"],
                    manifest["chunk_size"],
                    manifest["chunk_count"],
                    json.dumps(manifest),
                    now(),
                ),
            )
            db.executemany(
                "INSERT INTO chunks (backup_id, idx, size, sha256, telegram_message_id, "
                "telegram_file_id, verified_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        backup_id,
                        c.idx,
                        c.size,
                        c.sha256,
                        c.telegram_message_id,
                        c.telegram_file_id,
                        c.verified_at,
                    )
                    for c in chunks
                ],
            )

    def add_copy(self, backup_id: str, destination: str, location: str) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO copies (backup_id, destination, location, verified_at) "
                "VALUES (?, ?, ?, ?)",
                (backup_id, destination, location, now()),
            )

    def remove_copy(self, backup_id: str, destination: str) -> None:
        with self._connect() as db:
            db.execute(
                "DELETE FROM copies WHERE backup_id = ? AND destination = ?",
                (backup_id, destination),
            )

    def get(self, backup_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM backups WHERE id = ?", (backup_id,)).fetchone()
        return _row(row) if row else None

    def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM backups ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_row(r) for r in rows]

    def chunks(self, backup_id: str) -> list[Chunk]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT idx, size, sha256, telegram_message_id, telegram_file_id, verified_at "
                "FROM chunks WHERE backup_id = ? ORDER BY idx",
                (backup_id,),
            ).fetchall()
        return [Chunk(**dict(r)) for r in rows]

    def copies(self, backup_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM copies WHERE backup_id = ?", (backup_id,)).fetchall()
        return [dict(r) for r in rows]

    def export_json(self) -> str:
        """Portable copy (no secrets) for off-site destinations."""
        backups = self.recent(limit=100_000)
        for b in backups:
            b["chunks"] = [_chunk_dict(c) for c in self.chunks(b["id"])]
            b["copies"] = self.copies(b["id"])
        return json.dumps({"format": "eduintel-backup-registry/1", "backups": backups}, indent=2)


def _chunk_dict(chunk: Chunk) -> dict[str, Any]:
    return {
        "idx": chunk.idx,
        "size": chunk.size,
        "sha256": chunk.sha256,
        "telegram_message_id": chunk.telegram_message_id,
        "telegram_file_id": chunk.telegram_file_id,
        "verified_at": chunk.verified_at,
    }


def _row(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    if data.get("manifest"):
        data["manifest"] = json.loads(data["manifest"])
    return data
