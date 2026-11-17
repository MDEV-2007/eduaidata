"""Streaming authenticated encryption for backup archives (format "EIBK", version 1).

AES-256-GCM over fixed-size segments, so archives of any size are encrypted and decrypted
with bounded memory. Layout::

    header  = b"EIBK" | version (1) | key_id_len (1) | key_id | nonce_prefix (7) | segment_size (4)
    segment = length (4, big endian) | ciphertext+tag
    nonce   = nonce_prefix (7) | segment_index (4) | final_flag (1)

The header is authenticated as associated data of every segment; the final flag makes
truncation and appended data detectable; segment indices make reordering detectable.
Keys never enter the archive: only their identifier does.
"""

from __future__ import annotations

import base64
import contextlib
import os
import re
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"EIBK"
VERSION = 1
SEGMENT_SIZE = 4 * 1024 * 1024
_KEY_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


class ArchiveIntegrityError(RuntimeError):
    """Archive failed authentication, was truncated, reordered or has trailing data."""


# --------------------------------------------------------------------------- keys


class Keyring:
    """Directory of ``<key_id>.key`` files (base64 of 32 random bytes), kept outside the
    repository and outside backup archives."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def path(self, key_id: str) -> Path:
        if not _KEY_ID_RE.match(key_id):
            raise ValueError("key id must be 1-32 chars of a-z, 0-9 and '-'")
        return self.directory / f"{key_id}.key"

    def load(self, key_id: str) -> bytes:
        path = self.path(key_id)
        if not path.exists():
            raise FileNotFoundError(f"backup key '{key_id}' not found in {self.directory}")
        key = base64.b64decode(path.read_text().strip(), validate=True)
        if len(key) != 32:
            raise ValueError(f"backup key '{key_id}' is not 256 bits")
        return key

    def create(self, key_id: str) -> Path:
        path = self.path(key_id)
        if path.exists():
            raise FileExistsError(f"backup key '{key_id}' already exists; never overwrite keys")
        self.directory.mkdir(parents=True, exist_ok=True)
        path.write_text(base64.b64encode(AESGCM.generate_key(bit_length=256)).decode() + "\n")
        with contextlib.suppress(OSError):  # Windows ignores POSIX modes
            path.chmod(0o600)
        return path


# --------------------------------------------------------------------------- writer


def _header(key_id: str, nonce_prefix: bytes, segment_size: int) -> bytes:
    kid = key_id.encode()
    return MAGIC + bytes([VERSION, len(kid)]) + kid + nonce_prefix + struct.pack(">I", segment_size)


class EncryptingWriter:
    """File-like sink: ``write`` plaintext, ``close`` to emit the final segment."""

    def __init__(
        self, sink: BinaryIO, key: bytes, key_id: str, *, segment_size: int = SEGMENT_SIZE
    ) -> None:
        self._sink = sink
        self._aead = AESGCM(key)
        self._prefix = os.urandom(7)
        self._segment_size = segment_size
        self._header = _header(key_id, self._prefix, segment_size)
        self._buffer = bytearray()
        self._index = 0
        self._closed = False
        sink.write(self._header)

    def _emit(self, chunk: bytes, final: bool) -> None:
        nonce = self._prefix + struct.pack(">I", self._index) + (b"\x01" if final else b"\x00")
        sealed = self._aead.encrypt(nonce, chunk, self._header)
        self._sink.write(struct.pack(">I", len(sealed)))
        self._sink.write(sealed)
        self._index += 1

    def write(self, data: bytes) -> int:
        if self._closed:
            raise ValueError("writer closed")
        self._buffer += data
        while len(self._buffer) > self._segment_size:
            self._emit(bytes(self._buffer[: self._segment_size]), final=False)
            del self._buffer[: self._segment_size]
        return len(data)

    def flush(self) -> None:
        self._sink.flush()

    def close(self) -> None:
        if not self._closed:
            self._emit(bytes(self._buffer), final=True)
            self._buffer.clear()
            self._closed = True
            self._sink.flush()


# --------------------------------------------------------------------------- reader


def read_key_id(source: BinaryIO) -> str:
    head = source.read(6)
    if len(head) != 6 or head[:4] != MAGIC or head[4] != VERSION:
        raise ArchiveIntegrityError("not an EIBK v1 archive")
    kid = source.read(head[5])
    return kid.decode()


def decrypt_segments(source: BinaryIO, keyring: Keyring) -> Iterator[bytes]:
    """Yield authenticated plaintext segments; raise on any integrity problem."""
    head = source.read(6)
    if len(head) != 6 or head[:4] != MAGIC or head[4] != VERSION:
        raise ArchiveIntegrityError("not an EIBK v1 archive")
    kid = source.read(head[5])
    prefix = source.read(7)
    size_raw = source.read(4)
    if len(prefix) != 7 or len(size_raw) != 4:
        raise ArchiveIntegrityError("truncated header")
    header = head + kid + prefix + size_raw
    segment_size = struct.unpack(">I", size_raw)[0]
    aead = AESGCM(keyring.load(kid.decode()))
    index = 0
    while True:
        length_raw = source.read(4)
        if len(length_raw) != 4:
            raise ArchiveIntegrityError("archive truncated before final segment")
        length = struct.unpack(">I", length_raw)[0]
        if length > segment_size + 16:
            raise ArchiveIntegrityError("segment larger than declared size")
        sealed = source.read(length)
        if len(sealed) != length:
            raise ArchiveIntegrityError("archive truncated inside a segment")
        plain: bytes | None = None
        final = False
        for flag in (b"\x00", b"\x01"):
            nonce = prefix + struct.pack(">I", index) + flag
            try:
                plain = aead.decrypt(nonce, sealed, header)
                final = flag == b"\x01"
                break
            except InvalidTag:
                continue
        if plain is None:
            raise ArchiveIntegrityError(f"segment {index} failed authentication")
        yield plain
        index += 1
        if final:
            if source.read(1):
                raise ArchiveIntegrityError("unexpected data after final segment")
            return


class DecryptingReader:
    """File-like reader over ``decrypt_segments`` (for zstd / tar streaming)."""

    def __init__(self, source: BinaryIO, keyring: Keyring) -> None:
        self._segments = decrypt_segments(source, keyring)
        self._buffer = b""
        self._done = False

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        while not self._done and (size < 0 or len(self._buffer) < size):
            try:
                self._buffer += next(self._segments)
            except StopIteration:
                self._done = True
        if size < 0:
            out, self._buffer = self._buffer, b""
        else:
            out, self._buffer = self._buffer[:size], self._buffer[size:]
        return out
