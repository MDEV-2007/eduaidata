"""Off-site archival to a private Telegram channel (docs/TELEGRAM_ARCHIVAL.md).

Lifecycle (extratask.md §11.4): every chunk of a locally verified backup is uploaded in
order, downloaded back and checked against its SHA-256, and its message id and file id
are recorded in the registry. Only when all chunks verify is an index (outer manifest +
message/file ids, no secrets, no personal data) uploaded and the backup marked
``archived``. Interrupted runs resume: verified chunks are skipped, uploaded-but-unverified
chunks are verified, chunks that fail verification are uploaded again.
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from eduintel.backup import archive
from eduintel.backup.registry import BackupStatus, Chunk, Registry
from eduintel.backup.service import VERIFIED, apply_local_retention, paths
from eduintel.backup.telegram import MAX_DOWNLOAD_BYTES, TelegramClient
from eduintel.core.config import Settings

INDEX_FORMAT = "eduintel-telegram-index/1"


class ArchivalError(RuntimeError):
    pass


def _caption(backup_id: str, chunk: Chunk, total: int) -> str:
    return f"#eibk {backup_id} part {chunk.idx + 1}/{total} sha256 {chunk.sha256}"


async def _verify_remote(client: TelegramClient, file_id: str, expected: Chunk) -> bool:
    with tempfile.TemporaryDirectory(prefix="ei-verify-") as tmp:
        target = Path(tmp) / "part"
        size = await client.download(file_id, target)
        return size == expected.size and archive.sha256_file(target) == expected.sha256


async def archive_backup(
    settings: Settings, client: TelegramClient, reg: Registry, backup_id: str
) -> dict[str, Any]:
    if not settings.telegram_chat_id:
        raise ArchivalError("Telegram chat id is not configured")
    backup = reg.get(backup_id)
    if backup is None or backup["status"] not in VERIFIED:
        raise ArchivalError(f"{backup_id} is not a verified backup")
    chunks = reg.chunks(backup_id)
    if any(c.size > MAX_DOWNLOAD_BYTES for c in chunks):
        raise ArchivalError("chunks above 20 MB cannot be verified through the Bot API")
    directory = paths(settings).archive_dir(backup_id)
    chat = settings.telegram_chat_id
    uploaded = verified = 0

    for chunk in chunks:
        if chunk.verified_at and chunk.telegram_file_id:
            continue
        if chunk.telegram_file_id:  # uploaded before an interruption: verify it
            if await _verify_remote(client, chunk.telegram_file_id, chunk):
                reg.mark_chunk_verified(backup_id, chunk.idx)
                verified += 1
                continue
            reg.clear_upload(backup_id, chunk.idx)
        local = directory / archive.chunk_name(backup_id, chunk.idx)
        if not local.exists() or archive.sha256_file(local) != chunk.sha256:
            raise ArchivalError(f"local chunk {chunk.idx + 1} is missing or corrupt")
        message = await client.send_document(
            chat,
            local,
            filename=local.name,
            caption=_caption(backup_id, chunk, len(chunks)),
        )
        file_id = message["document"]["file_id"]
        reg.mark_uploaded(backup_id, chunk.idx, message_id=message["message_id"], file_id=file_id)
        uploaded += 1
        if not await _verify_remote(client, file_id, chunk):
            reg.clear_upload(backup_id, chunk.idx)
            raise ArchivalError(f"chunk {chunk.idx + 1} failed verification after upload")
        reg.mark_chunk_verified(backup_id, chunk.idx)
        verified += 1

    chunks = reg.chunks(backup_id)
    if not all(c.verified_at and c.telegram_file_id for c in chunks):
        raise ArchivalError("not every chunk is verified; backup stays local_verified")

    if not any(c["destination"] == "telegram" for c in reg.copies(backup_id)):
        index = {
            "format": INDEX_FORMAT,
            "manifest": backup["manifest"],
            "chunks": [
                {
                    "idx": c.idx,
                    "size": c.size,
                    "sha256": c.sha256,
                    "telegram_message_id": c.telegram_message_id,
                    "telegram_file_id": c.telegram_file_id,
                }
                for c in chunks
            ],
        }
        with tempfile.TemporaryDirectory(prefix="ei-index-") as tmp:
            path = Path(tmp) / f"{backup_id}.index.json"
            path.write_text(json.dumps(index, indent=2))
            message = await client.send_document(
                chat,
                path,
                filename=path.name,
                caption=f"#eibk-index {backup_id} chunks {len(chunks)} "
                f"sha256 {backup['archive_sha256']}",
            )
        reg.add_copy(backup_id, "telegram", f"chat={chat} index_message={message['message_id']}")
    reg.update(backup_id, status=BackupStatus.ARCHIVED.value)
    removed = apply_local_retention(settings, reg)
    return {
        "backup_id": backup_id,
        "chunks": len(chunks),
        "uploaded": uploaded,
        "verified": verified,
        "status": BackupStatus.ARCHIVED.value,
        "local_retention_removed": removed,
    }


async def archive_pending(
    settings: Settings, client: TelegramClient, reg: Registry
) -> list[dict[str, Any]]:
    """Archive (or resume) every locally verified backup that is not archived yet."""
    pending = [
        b
        for b in reg.recent(limit=500)
        if b["status"] == BackupStatus.LOCAL_VERIFIED.value and b["local_present"]
    ]
    results = []
    for backup in reversed(pending):  # oldest first
        results.append(await archive_backup(settings, client, reg, backup["id"]))
    return results


async def fetch_backup(
    settings: Settings, client: TelegramClient, reg: Registry, backup_id: str
) -> dict[str, Any]:
    """Download an archived backup's chunks back to the local archive directory."""
    backup = reg.get(backup_id)
    if backup is None:
        raise ArchivalError(f"unknown backup {backup_id}")
    chunks = reg.chunks(backup_id)
    directory = paths(settings).archive_dir(backup_id)
    directory.mkdir(parents=True, exist_ok=True)
    downloaded = 0
    for chunk in chunks:
        target = directory / archive.chunk_name(backup_id, chunk.idx)
        if target.exists() and archive.sha256_file(target) == chunk.sha256:
            continue
        if not chunk.telegram_file_id:
            raise ArchivalError(f"chunk {chunk.idx + 1} has no Telegram copy")
        partial = target.with_suffix(target.suffix + ".download")
        await client.download(chunk.telegram_file_id, partial)
        if archive.sha256_file(partial) != chunk.sha256:
            partial.unlink(missing_ok=True)
            raise ArchivalError(f"downloaded chunk {chunk.idx + 1} failed its checksum")
        partial.replace(target)
        downloaded += 1
    bad = archive.verify_chunks(directory, backup_id, chunks)
    if bad:
        raise ArchivalError(f"chunks still invalid after download: {[i + 1 for i in bad]}")
    if backup.get("manifest"):
        (directory / f"{backup_id}.manifest.json").write_text(
            json.dumps(backup["manifest"], indent=2)
        )
    reg.update(backup_id, local_present=1)
    return {"backup_id": backup_id, "chunks": len(chunks), "downloaded": downloaded}


def import_index(reg: Registry, index: dict[str, Any]) -> str:
    """Register a backup from a ``<id>.index.json`` saved from the Telegram channel."""
    if index.get("format") != INDEX_FORMAT:
        raise ArchivalError("not an EduIntelligence Telegram index")
    chunks = [
        Chunk(
            idx=c["idx"],
            size=c["size"],
            sha256=c["sha256"],
            telegram_message_id=c["telegram_message_id"],
            telegram_file_id=c["telegram_file_id"],
            verified_at=None,
        )
        for c in index["chunks"]
    ]
    manifest = index["manifest"]
    if len(chunks) != manifest["chunk_count"]:
        raise ArchivalError("index chunk count does not match its manifest")
    reg.import_backup(manifest, chunks, BackupStatus.ARCHIVED.value)
    return str(manifest["backup_id"])


def import_manifest(settings: Settings, reg: Registry, manifest: dict[str, Any]) -> str:
    """Register a backup from its outer ``<id>.manifest.json`` (e.g. chunks copied back
    from the external disk) and verify every chunk on disk before trusting it."""
    if manifest.get("format") != "eduintel-backup/2":
        raise ArchivalError("not an EduIntelligence backup manifest")
    chunks = [Chunk(idx=c["idx"], size=c["size"], sha256=c["sha256"]) for c in manifest["chunks"]]
    if len(chunks) != manifest["chunk_count"]:
        raise ArchivalError("manifest chunk count does not match its chunk list")
    backup_id = str(manifest["backup_id"])
    directory = paths(settings).archive_dir(backup_id)
    bad = archive.verify_chunks(directory, backup_id, chunks)
    if bad:
        raise ArchivalError(f"chunks missing or corrupt in {directory}: {[i + 1 for i in bad]}")
    reg.import_backup(manifest, chunks, BackupStatus.LOCAL_VERIFIED.value)
    reg.update(backup_id, local_present=1)
    return backup_id


# --------------------------------------------------------------------------- retention


@dataclass(frozen=True, slots=True)
class RetentionPlan:
    keep: list[str]
    expired: list[str]


def retention_plan(
    backups: list[dict[str, Any]], *, daily: int, weekly: int, monthly: int
) -> RetentionPlan:
    """GFS selection over archived backups: newest per day / ISO week / month.

    The newest archived backup is always kept. The Bot API cannot delete messages older
    than 48 hours, so expired archives are reported, never deleted automatically.
    """
    archived = sorted(
        (b for b in backups if b["status"] == BackupStatus.ARCHIVED.value),
        key=lambda b: b["created_at"],
        reverse=True,
    )
    keep: list[str] = []
    seen: dict[str, set[str]] = {"d": set(), "w": set(), "m": set()}
    limits = {"d": daily, "w": weekly, "m": monthly}
    for backup in archived:
        ts = datetime.fromisoformat(backup["created_at"])
        iso = ts.isocalendar()
        keys = {
            "d": ts.date().isoformat(),
            "w": f"{iso.year}-W{iso.week}",
            "m": ts.strftime("%Y-%m"),
        }
        chosen = False
        for bucket, key in keys.items():
            if key not in seen[bucket] and len(seen[bucket]) < limits[bucket]:
                seen[bucket].add(key)
                chosen = True
        if chosen or not keep:
            keep.append(backup["id"])
    return RetentionPlan(keep, [b["id"] for b in archived if b["id"] not in keep])


def overdue(reg: Registry, now: datetime, hours: int = 48) -> bool:
    times = [
        datetime.fromisoformat(b["created_at"])
        for b in reg.recent(limit=200)
        if b["status"] in VERIFIED
    ]
    return not times or now - max(times) > timedelta(hours=hours)


def utcnow() -> datetime:
    return datetime.now(UTC)
