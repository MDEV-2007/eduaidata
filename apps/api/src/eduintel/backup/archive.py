"""Archive pipeline: directory -> tar -> zstd -> EIBK (AES-256-GCM) -> fixed-size chunks.

Everything streams; memory stays bounded by the zstd window and one encryption segment.
"""

from __future__ import annotations

import hashlib
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import zstandard

from eduintel.backup.crypto import DecryptingReader, EncryptingWriter, Keyring
from eduintel.backup.registry import Chunk

_IO = 1024 * 1024


class _HashingSink:
    """Counts and hashes bytes on their way to a file."""

    def __init__(self, target: BinaryIO) -> None:
        self.target = target
        self.digest = hashlib.sha256()
        self.size = 0

    def write(self, data: bytes) -> int:
        self.digest.update(data)
        self.size += len(data)
        self.target.write(data)
        return len(data)

    def flush(self) -> None:
        self.target.flush()


class _CountingSink:
    def __init__(self, target: EncryptingWriter) -> None:
        self.target = target
        self.size = 0

    def write(self, data: bytes) -> int:
        self.size += len(data)
        return self.target.write(data)

    def flush(self) -> None:
        self.target.flush()


@dataclass(frozen=True, slots=True)
class ArchiveResult:
    path: Path
    size: int
    sha256: str
    compressed_size: int
    plain_size: int


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(_IO):
            digest.update(block)
    return digest.hexdigest()


def build_archive(
    source_dir: Path,
    archive_path: Path,
    *,
    keyring: Keyring,
    key_id: str,
    zstd_level: int = 3,
) -> ArchiveResult:
    key = keyring.load(key_id)
    plain_size = sum(p.stat().st_size for p in source_dir.rglob("*") if p.is_file())
    with archive_path.open("wb") as raw:
        hashing = _HashingSink(raw)
        encryptor = EncryptingWriter(hashing, key, key_id)  # type: ignore[arg-type]
        counting = _CountingSink(encryptor)
        compressor = zstandard.ZstdCompressor(level=zstd_level, threads=-1)
        with (
            compressor.stream_writer(counting, closefd=False) as zstd_stream,  # type: ignore[arg-type]
            tarfile.open(fileobj=zstd_stream, mode="w|") as tar,
        ):
            for path in sorted(source_dir.rglob("*")):
                tar.add(path, arcname=path.relative_to(source_dir).as_posix(), recursive=False)
        encryptor.close()
    return ArchiveResult(
        archive_path, hashing.size, hashing.digest.hexdigest(), counting.size, plain_size
    )


def split(archive_path: Path, out_dir: Path, backup_id: str, chunk_size: int) -> list[Chunk]:
    """Write ``<backup_id>.part0001`` ... and return their sizes and SHA-256."""
    out_dir.mkdir(parents=True, exist_ok=True)
    chunks: list[Chunk] = []
    with archive_path.open("rb") as source:
        idx = 0
        while True:
            data = source.read(chunk_size)
            if not data:
                break
            path = out_dir / chunk_name(backup_id, idx)
            path.write_bytes(data)
            chunks.append(Chunk(idx=idx, size=len(data), sha256=hashlib.sha256(data).hexdigest()))
            idx += 1
    return chunks


def chunk_name(backup_id: str, idx: int) -> str:
    return f"{backup_id}.part{idx + 1:04d}"


class ChunkVerificationError(RuntimeError):
    pass


def verify_chunks(directory: Path, backup_id: str, expected: list[Chunk]) -> list[int]:
    """Indices of chunks that are missing or whose checksum does not match."""
    bad: list[int] = []
    for chunk in expected:
        path = directory / chunk_name(backup_id, chunk.idx)
        if (
            not path.exists()
            or path.stat().st_size != chunk.size
            or sha256_file(path) != chunk.sha256
        ):
            bad.append(chunk.idx)
    return bad


def reassemble(
    directory: Path, backup_id: str, expected: list[Chunk], archive_sha256: str, out: Path
) -> Path:
    bad = verify_chunks(directory, backup_id, expected)
    if bad:
        raise ChunkVerificationError(f"missing or corrupt chunks: {[i + 1 for i in bad]}")
    digest = hashlib.sha256()
    with out.open("wb") as target:
        for chunk in sorted(expected, key=lambda c: c.idx):
            with (directory / chunk_name(backup_id, chunk.idx)).open("rb") as source:
                while block := source.read(_IO):
                    digest.update(block)
                    target.write(block)
    if digest.hexdigest() != archive_sha256:
        out.unlink(missing_ok=True)
        raise ChunkVerificationError("reassembled archive checksum mismatch")
    return out


def extract(archive_path: Path, keyring: Keyring, destination: Path) -> None:
    """Authenticate, decompress and unpack (tar 'data' filter: no absolute paths, links
    outside the destination or device files)."""
    destination.mkdir(parents=True, exist_ok=True)
    with archive_path.open("rb") as raw:
        decrypted = DecryptingReader(raw, keyring)
        reader = zstandard.ZstdDecompressor().stream_reader(decrypted)  # type: ignore[arg-type]
        with tarfile.open(fileobj=reader, mode="r|") as tar:
            tar.extractall(destination, filter="data")
