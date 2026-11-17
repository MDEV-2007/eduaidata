"""Quarantine object storage for uploaded files (S3-compatible or local directory)."""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
from pathlib import Path
from typing import Protocol

from minio import Minio
from minio.commonconfig import ENABLED, Filter
from minio.error import S3Error
from minio.lifecycleconfig import Expiration, LifecycleConfig, Rule

from eduintel.core.config import ObjectStoreKind, Settings

logger = logging.getLogger(__name__)
_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9/._-]{1,250}$")


def _check_key(key: str) -> str:
    if not _KEY_RE.match(key) or ".." in key:
        raise ValueError("invalid object key")
    return key


class ObjectStore(Protocol):
    async def put_file(self, key: str, path: Path) -> None: ...
    async def download(self, key: str, destination: Path) -> None: ...
    async def delete(self, key: str) -> None: ...
    async def list_keys(self, prefix: str) -> list[str]: ...


class LocalObjectStore:
    """Filesystem store for single-host development and tests."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / _check_key(key)).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("invalid object key")
        return path

    async def put_file(self, key: str, path: Path) -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.copyfile, path, target)

    async def download(self, key: str, destination: Path) -> None:
        await asyncio.to_thread(shutil.copyfile, self._path(key), destination)

    async def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    async def list_keys(self, prefix: str) -> list[str]:
        base = self.root / prefix
        if not base.exists():
            return []
        return sorted(p.relative_to(self.root).as_posix() for p in base.rglob("*") if p.is_file())


class S3ObjectStore:
    def __init__(self, settings: Settings) -> None:
        self.bucket = settings.s3_bucket
        self.retention_days = settings.upload_retention_days
        self.client = Minio(
            settings.s3_endpoint,
            access_key=settings.s3_access_key.get_secret_value(),
            secret_key=settings.s3_secret_key.get_secret_value(),
            secure=settings.s3_secure,
        )

    def ensure_bucket(self) -> None:
        """Create the bucket and, where supported, an expiry rule as a second line of
        defense. The worker's ``mark_expired_files`` cron is the primary enforcement."""
        if not self.client.bucket_exists(self.bucket):
            self.client.make_bucket(self.bucket)
        rule = Rule(
            ENABLED,
            rule_filter=Filter(prefix="uploads/"),  # never model artifacts
            rule_id="expire-quarantine",
            expiration=Expiration(days=self.retention_days),
        )
        try:
            self.client.set_bucket_lifecycle(self.bucket, LifecycleConfig([rule]))
        except S3Error as exc:
            logger.warning("bucket lifecycle not supported", extra={"code": exc.code})

    async def put_file(self, key: str, path: Path) -> None:
        await asyncio.to_thread(self.client.fput_object, self.bucket, _check_key(key), str(path))

    async def download(self, key: str, destination: Path) -> None:
        await asyncio.to_thread(
            self.client.fget_object, self.bucket, _check_key(key), str(destination)
        )

    async def list_keys(self, prefix: str) -> list[str]:
        objects = await asyncio.to_thread(
            lambda: list(self.client.list_objects(self.bucket, prefix=prefix, recursive=True))
        )
        return sorted(str(o.object_name) for o in objects)

    async def delete(self, key: str) -> None:
        try:
            await asyncio.to_thread(self.client.remove_object, self.bucket, _check_key(key))
        except S3Error as exc:
            if exc.code != "NoSuchKey":
                raise


def build_object_store(settings: Settings) -> ObjectStore:
    if settings.object_store is ObjectStoreKind.LOCAL:
        return LocalObjectStore(Path(settings.local_store_path))
    store = S3ObjectStore(settings)
    store.ensure_bucket()
    return store
