"""Independent physical copy on an external disk (extratask.md §11, §14.3).

The disk is mounted at ``EI_EXTERNAL_BACKUP_DIR`` (``/external`` in the backup container).
Copies are written only when the marker file ``.eduintel-external`` exists at its root:
an unplugged disk leaves an empty mount point, and without the marker the backup would
silently land on the internal SSD again. Every copied file is checksum-verified.

External retention is independent of Telegram retention. An external copy is removed only
beyond ``EI_EXTERNAL_KEEP`` and only while the backup still exists locally or on
Telegram, so no backup ever disappears from every destination.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from eduintel.backup import archive
from eduintel.backup.registry import BackupStatus, Registry
from eduintel.backup.service import VERIFIED, paths
from eduintel.core.config import Settings

MARKER = ".eduintel-external"
SUBDIR = "eduintel-backups"


class ExternalUnavailableError(RuntimeError):
    pass


def root(settings: Settings) -> Path | None:
    return Path(settings.external_backup_dir) if settings.external_backup_dir else None


def available(settings: Settings) -> bool:
    base = root(settings)
    return bool(base and (base / MARKER).is_file())


def copy_backup(settings: Settings, reg: Registry, backup_id: str) -> dict[str, Any]:
    base = root(settings)
    if base is None or not available(settings):
        raise ExternalUnavailableError("external disk not mounted (marker file missing)")
    backup = reg.get(backup_id)
    if backup is None or backup["status"] not in VERIFIED or not backup["local_present"]:
        raise ExternalUnavailableError(f"{backup_id} has no verified local copy to copy")
    source = paths(settings).archive_dir(backup_id)
    target = base / SUBDIR / backup_id
    partial = target.with_name(backup_id + ".partial")
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    chunks = reg.chunks(backup_id)
    for chunk in chunks:
        name = archive.chunk_name(backup_id, chunk.idx)
        shutil.copyfile(source / name, partial / name)
    manifest = source / f"{backup_id}.manifest.json"
    if manifest.exists():
        shutil.copyfile(manifest, partial / manifest.name)
    bad = archive.verify_chunks(partial, backup_id, chunks)
    if bad:
        shutil.rmtree(partial, ignore_errors=True)
        raise ExternalUnavailableError(f"external copy failed verification: {bad}")
    shutil.rmtree(target, ignore_errors=True)
    partial.rename(target)
    reg.add_copy(backup_id, "external", str(target))
    return {"backup_id": backup_id, "chunks": len(chunks), "path": str(target)}


def copy_missing(settings: Settings, reg: Registry) -> list[dict[str, Any]]:
    """Copy every verified local backup that has no external copy yet (newest first)."""
    if not available(settings):
        return []
    done = []
    for backup in reg.recent(limit=200):
        if backup["status"] not in VERIFIED or not backup["local_present"]:
            continue
        if any(c["destination"] == "external" for c in reg.copies(backup["id"])):
            continue
        done.append(copy_backup(settings, reg, backup["id"]))
    done.extend({"removed": r} for r in apply_retention(settings, reg))
    return done


def apply_retention(settings: Settings, reg: Registry) -> list[str]:
    base = root(settings)
    if base is None or not available(settings):
        return []
    external = [
        b
        for b in reg.recent(limit=10_000)
        if any(c["destination"] == "external" for c in reg.copies(b["id"]))
    ]
    removed = []
    for backup in external[settings.external_keep :]:
        elsewhere = backup["local_present"] or backup["status"] == BackupStatus.ARCHIVED.value
        if not elsewhere:
            continue  # the external disk holds the only copy: keep it
        shutil.rmtree(base / SUBDIR / backup["id"], ignore_errors=True)
        reg.remove_copy(backup["id"], "external")
        removed.append(backup["id"])
    return removed
