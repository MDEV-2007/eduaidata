"""Backup v2: authenticated streaming encryption, archive pipeline, chunks, registry."""

from __future__ import annotations

import io
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from eduintel.backup import archive
from eduintel.backup.crypto import (
    ArchiveIntegrityError,
    DecryptingReader,
    EncryptingWriter,
    Keyring,
)
from eduintel.backup.registry import BackupStatus, Registry
from eduintel.backup.scheduler import due_kind
from eduintel.backup.storage import InsufficientSpaceError, ensure_space, required_free_bytes


@pytest.fixture
def keyring(tmp_path: Path) -> Keyring:
    ring = Keyring(tmp_path / "keys")
    ring.create("k1")
    return ring


def _encrypt(data: bytes, ring: Keyring, segment: int = 1000) -> bytes:
    out = io.BytesIO()
    writer = EncryptingWriter(out, ring.load("k1"), "k1", segment_size=segment)
    writer.write(data)
    writer.close()
    return out.getvalue()


def test_roundtrip_multi_segment(keyring: Keyring) -> None:
    data = os.urandom(5_500)
    sealed = _encrypt(data, keyring)
    assert DecryptingReader(io.BytesIO(sealed), keyring).read() == data
    assert data not in sealed


@pytest.mark.parametrize("damage", ["flip", "truncate", "append", "drop_segment"])
def test_tampering_is_detected(keyring: Keyring, damage: str) -> None:
    sealed = bytearray(_encrypt(os.urandom(3_500), keyring))
    if damage == "flip":
        sealed[60] ^= 0x01
    elif damage == "truncate":
        sealed = sealed[:-10]
    elif damage == "append":
        sealed += b"x"
    else:  # remove the final segment entirely
        sealed = sealed[: len(sealed) - (4 + 500 + 16)]
    with pytest.raises(ArchiveIntegrityError):
        DecryptingReader(io.BytesIO(bytes(sealed)), keyring).read()


def test_wrong_key_fails(keyring: Keyring, tmp_path: Path) -> None:
    sealed = _encrypt(b"secret", keyring)
    other = Keyring(tmp_path / "other")
    other.create("k1")
    with pytest.raises(ArchiveIntegrityError):
        DecryptingReader(io.BytesIO(sealed), other).read()


def test_keys_are_never_overwritten(keyring: Keyring) -> None:
    with pytest.raises(FileExistsError):
        keyring.create("k1")


def test_archive_chunks_reassemble_and_extract(keyring: Keyring, tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "clickhouse").mkdir(parents=True)
    (src / "postgres.dump").write_bytes(os.urandom(300_000))
    (src / "clickhouse" / "part.bin").write_bytes(b"A" * 500_000)
    result = archive.build_archive(src, tmp_path / "b1.eibk", keyring=keyring, key_id="k1")
    assert result.compressed_size < result.plain_size  # the repetitive file compresses
    chunks = archive.split(result.path, tmp_path / "chunks", "b1", chunk_size=100_000)
    assert len(chunks) == -(-result.size // 100_000)
    assert archive.verify_chunks(tmp_path / "chunks", "b1", chunks) == []

    (tmp_path / "chunks" / archive.chunk_name("b1", 1)).unlink()
    assert archive.verify_chunks(tmp_path / "chunks", "b1", chunks) == [1]
    with pytest.raises(archive.ChunkVerificationError):
        archive.reassemble(tmp_path / "chunks", "b1", chunks, result.sha256, tmp_path / "re")

    archive.split(result.path, tmp_path / "chunks", "b1", chunk_size=100_000)
    rebuilt = archive.reassemble(tmp_path / "chunks", "b1", chunks, result.sha256, tmp_path / "re")
    archive.extract(rebuilt, keyring, tmp_path / "out")
    assert (tmp_path / "out" / "postgres.dump").read_bytes() == (src / "postgres.dump").read_bytes()
    assert (tmp_path / "out" / "clickhouse" / "part.bin").read_bytes() == b"A" * 500_000


def test_registry_lifecycle_and_export(tmp_path: Path) -> None:
    reg = Registry(tmp_path / "registry.db")
    reg.create("b1", kind="daily", app_version="abc", key_id="k1")
    reg.set_chunks("b1", [archive.Chunk(0, 10, "aa"), archive.Chunk(1, 5, "bb")])
    reg.update("b1", status=BackupStatus.LOCAL_VERIFIED.value, manifest={"files": 2})
    reg.mark_uploaded("b1", 0, message_id=11, file_id="F")
    assert reg.get("b1")["manifest"] == {"files": 2}  # type: ignore[index]
    assert reg.chunks("b1")[0].telegram_message_id == 11
    assert '"telegram_message_id": 11' in reg.export_json()
    with pytest.raises(ValueError):
        reg.update("b1", id="x")


def test_space_guard(tmp_path: Path) -> None:
    assert required_free_bytes(None, minimum=10) == 10
    assert required_free_bytes(100, minimum=10) == 300
    with pytest.raises(InsufficientSpaceError):
        ensure_space(tmp_path, 10**18, critical_free_bytes=0)


def test_scheduler_catches_up_by_kind(tmp_path: Path) -> None:
    reg = Registry(tmp_path / "r.db")
    now = datetime(2026, 11, 17, 12, tzinfo=UTC)
    assert due_kind(reg, now) == "monthly"

    def add(bid: str, kind: str, when: datetime) -> None:
        reg.create(bid, kind=kind, app_version="x", key_id="k1")
        with reg._connect() as db:  # backdate for the test
            db.execute(
                "UPDATE backups SET created_at = ?, status = 'local_verified' WHERE id = ?",
                (when.isoformat(), bid),
            )

    add("m", "monthly", now - timedelta(days=10))
    assert due_kind(reg, now) == "weekly"
    add("w", "weekly", now - timedelta(days=2))
    assert due_kind(reg, now) == "daily"
    add("d", "daily", now - timedelta(hours=3))
    assert due_kind(reg, now) is None
