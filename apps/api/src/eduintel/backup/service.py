"""Backup orchestration (docs/BACKUP_STRATEGY.md).

Layout under ``EI_BACKUP_ROOT``::

    registry.db                 backup registry (SQLite, independent of PostgreSQL)
    archives/<id>/<id>.partNNNN encrypted chunks = the local recovery copy
    archives/<id>/<id>.manifest.json   outer manifest (no secrets, no personal data)
    staging/<id>/               temporary dump area, removed after the archive verifies
    clickhouse/                 ClickHouse server backup area (bind-mounted into it)
    restore/<id>/               temporary restore area
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from eduintel.backup import archive, sources
from eduintel.backup.crypto import Keyring
from eduintel.backup.registry import BackupStatus, Registry
from eduintel.backup.storage import directory_size, ensure_space, required_free_bytes
from eduintel.core import locks
from eduintel.core.config import Settings

logger = logging.getLogger(__name__)
FORMAT_VERSION = "eduintel-backup/2"
GIB = 2**30
VERIFIED = (BackupStatus.LOCAL_VERIFIED.value, BackupStatus.ARCHIVED.value)


@dataclass(frozen=True, slots=True)
class Paths:
    root: Path

    @property
    def registry(self) -> Path:
        return self.root / "registry.db"

    def archive_dir(self, backup_id: str) -> Path:
        return self.root / "archives" / backup_id

    def staging(self, backup_id: str) -> Path:
        return self.root / "staging" / backup_id

    @property
    def clickhouse(self) -> Path:
        return self.root / "clickhouse"

    def restore(self, backup_id: str) -> Path:
        return self.root / "restore" / backup_id


def paths(settings: Settings) -> Paths:
    return Paths(Path(settings.backup_root))


def registry(settings: Settings) -> Registry:
    return Registry(paths(settings).registry)


def keyring(settings: Settings) -> Keyring:
    return Keyring(Path(settings.backup_keyring))


async def run_backup(settings: Settings, kind: str) -> dict[str, Any]:
    """Run one backup while holding the cross-process backup lock (ML training defers)."""
    async with locks.backup_lock(settings.database_url.get_secret_value()):
        return await _run_backup(settings, kind)


async def latest_model_deployment(settings: Settings) -> datetime | None:
    """When an approved model was last deployed (§14.1: back up every model release)."""
    engine = create_async_engine(settings.database_url.get_secret_value(), pool_size=1)
    try:
        async with engine.connect() as conn:
            value = await conn.scalar(text("SELECT max(deployed_at) FROM ml_model_versions"))
    finally:
        await engine.dispose()
    return value if isinstance(value, datetime) else None


async def _run_backup(settings: Settings, kind: str) -> dict[str, Any]:
    p = paths(settings)
    reg = Registry(p.registry)
    ring = keyring(settings)
    ring.load(settings.backup_key_id)  # fail fast if the key is missing
    last = next((b["archive_size"] for b in reg.recent() if b["status"] in VERIFIED), None)
    ensure_space(
        p.root,
        required_free_bytes(last, minimum=int(settings.backup_min_free_gib * GIB)),
        critical_free_bytes=int(settings.disk_critical_gib * GIB),
    )
    backup_id = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{kind}"
    reg.create(
        backup_id, kind=kind, app_version=settings.code_version, key_id=settings.backup_key_id
    )
    staging = p.staging(backup_id)
    out_dir = p.archive_dir(backup_id)
    started = datetime.now(UTC)
    try:
        staging.mkdir(parents=True)
        p.clickhouse.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(sources.dump_postgres, settings, staging / "postgres.dump")
        pg_counts = await asyncio.to_thread(sources.postgres_counts, settings)
        pg_version = await asyncio.to_thread(sources.postgres_version, settings)
        ch = await asyncio.to_thread(
            sources.backup_clickhouse, settings, p.clickhouse, backup_id, staging / "clickhouse"
        )
        artifacts = await sources.copy_artifacts(settings, staging / "artifacts")
        inner: dict[str, Any] = {
            "format": FORMAT_VERSION,
            "backup_id": backup_id,
            "kind": kind,
            "created_at": started.isoformat(timespec="seconds"),
            "app_version": settings.code_version,
            "postgres": {"version": pg_version, "row_counts": pg_counts},
            "clickhouse": {**ch, "databases": list(sources.CH_DATABASES)},
            "artifacts": artifacts,
            "files": {
                path.relative_to(staging).as_posix(): {
                    "size": path.stat().st_size,
                    "sha256": archive.sha256_file(path),
                }
                for path in sorted(staging.rglob("*"))
                if path.is_file()
            },
        }
        (staging / "manifest.json").write_text(json.dumps(inner, indent=2))

        out_dir.mkdir(parents=True)
        packed = await asyncio.to_thread(
            archive.build_archive,
            staging,
            out_dir / f"{backup_id}.eibk",
            keyring=ring,
            key_id=settings.backup_key_id,
            zstd_level=settings.backup_zstd_level,
        )
        chunk_size = settings.backup_chunk_mib * 2**20
        chunks = await asyncio.to_thread(archive.split, packed.path, out_dir, backup_id, chunk_size)
        bad = await asyncio.to_thread(archive.verify_chunks, out_dir, backup_id, chunks)
        if bad:
            raise archive.ChunkVerificationError(f"chunks failed verification: {bad}")
        packed.path.unlink()  # chunks are the copy; never keep two
        outer = {
            "format": FORMAT_VERSION,
            "backup_id": backup_id,
            "kind": kind,
            "created_at": inner["created_at"],
            "app_version": settings.code_version,
            "database_versions": {"postgres": pg_version, "clickhouse": ch["version"]},
            "compression": {"format": "zstd", "level": settings.backup_zstd_level},
            "encryption": {"format": "EIBK/1 AES-256-GCM", "key_id": settings.backup_key_id},
            "plain_size": packed.plain_size,
            "compressed_size": packed.compressed_size,
            "archive_size": packed.size,
            "archive_sha256": packed.sha256,
            "chunk_size": chunk_size,
            "chunk_count": len(chunks),
            "chunks": [{"idx": c.idx, "size": c.size, "sha256": c.sha256} for c in chunks],
            "contents": sorted(inner["files"]),
            "row_counts": {"postgres": pg_counts, "clickhouse": ch["part_row_counts"]},
        }
        (out_dir / f"{backup_id}.manifest.json").write_text(json.dumps(outer, indent=2))
        reg.set_chunks(backup_id, chunks)
        reg.update(
            backup_id,
            status=BackupStatus.LOCAL_VERIFIED.value,
            archive_size=packed.size,
            archive_sha256=packed.sha256,
            plain_size=packed.plain_size,
            chunk_size=chunk_size,
            chunk_count=len(chunks),
            manifest=outer,
            local_present=1,
            verified_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        removed = apply_local_retention(settings, reg)
        logger.info(
            "backup verified",
            extra={"backup_id": backup_id, "chunks": len(chunks), "bytes": packed.size},
        )
        return {
            "backup_id": backup_id,
            "chunks": len(chunks),
            "archive_size": packed.size,
            "plain_size": packed.plain_size,
            "ratio": round(packed.plain_size / packed.size, 2) if packed.size else None,
            "seconds": round((datetime.now(UTC) - started).total_seconds(), 1),
            "local_retention_removed": removed,
        }
    except Exception as exc:
        reg.update(
            backup_id, status=BackupStatus.FAILED.value, error=str(exc)[:500], local_present=0
        )
        shutil.rmtree(out_dir, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(p.clickhouse / backup_id, ignore_errors=True)


def apply_local_retention(settings: Settings, reg: Registry) -> list[str]:
    """Keep the newest ``backup_local_keep`` verified local copies. Older local copies are
    removed only if they exist off-site (archived on Telegram or copied to an external
    disk) - a backup that exists nowhere else is never deleted."""
    p = paths(settings)
    local = [b for b in reg.recent(limit=10_000) if b["local_present"] and b["status"] in VERIFIED]
    removed: list[str] = []
    for backup in local[settings.backup_local_keep :]:
        offsite = backup["status"] == BackupStatus.ARCHIVED.value or bool(reg.copies(backup["id"]))
        if not offsite:
            logger.warning("local copy kept: not yet off-site", extra={"backup_id": backup["id"]})
            continue
        shutil.rmtree(p.archive_dir(backup["id"]), ignore_errors=True)
        reg.update(backup["id"], local_present=0)
        removed.append(backup["id"])
    return removed


def storage_report(settings: Settings) -> dict[str, Any]:
    from eduintel.backup.storage import disk_status  # noqa: PLC0415

    p = paths(settings)
    p.root.mkdir(parents=True, exist_ok=True)
    reg = Registry(p.registry)
    backups = reg.recent(limit=10_000)
    verified = [b for b in backups if b["status"] in VERIFIED]
    disk = disk_status(
        p.root,
        warning_free_bytes=int(settings.disk_warning_gib * GIB),
        critical_free_bytes=int(settings.disk_critical_gib * GIB),
    )
    sizes = [b["archive_size"] for b in verified if b["archive_size"]]
    return {
        "disk": {
            "path": disk.path,
            "total_bytes": disk.total_bytes,
            "free_bytes": disk.free_bytes,
            "level": disk.level.value,
        },
        "local_backups_bytes": directory_size(p.root / "archives"),
        "temporary_bytes": directory_size(p.root / "staging") + directory_size(p.root / "restore"),
        "latest_verified": verified[0]["id"] if verified else None,
        "latest_archived": next(
            (b["id"] for b in backups if b["status"] == BackupStatus.ARCHIVED.value), None
        ),
        "failed": [b["id"] for b in backups if b["status"] == BackupStatus.FAILED.value][:10],
        "pending_upload": [
            b["id"] for b in backups if b["status"] == BackupStatus.LOCAL_VERIFIED.value
        ],
        "restore_tested": next((b["id"] for b in backups if b.get("restore_tested_at")), None),
        "average_archive_bytes": int(sum(sizes) / len(sizes)) if sizes else None,
        "estimated_next_backup_needs_bytes": required_free_bytes(
            sizes[0] if sizes else None, minimum=int(settings.backup_min_free_gib * GIB)
        ),
    }
