"""Local storage management: capacity, usage by category, thresholds, growth estimate.

Read-only with respect to data: nothing here deletes database records. Cleanup of
temporary files lives in the backup service and only runs after destinations verify.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class DiskLevel(StrEnum):
    OK = "ok"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass(frozen=True, slots=True)
class DiskStatus:
    path: str
    total_bytes: int
    free_bytes: int
    level: DiskLevel

    @property
    def used_ratio(self) -> float:
        return 1 - self.free_bytes / self.total_bytes if self.total_bytes else 1.0


def disk_status(path: Path, *, warning_free_bytes: int, critical_free_bytes: int) -> DiskStatus:
    usage = shutil.disk_usage(path)
    if usage.free < critical_free_bytes:
        level = DiskLevel.CRITICAL
    elif usage.free < warning_free_bytes:
        level = DiskLevel.WARNING
    else:
        level = DiskLevel.OK
    return DiskStatus(str(path), usage.total, usage.free, level)


def directory_size(path: Path) -> int:
    """Total size of regular files below ``path`` (0 if it does not exist)."""
    if not path.exists():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file() and not p.is_symlink())


def required_free_bytes(last_backup_bytes: int | None, *, minimum: int) -> int:
    """Space a new backup needs before starting: staging + archive + chunks of the last
    backup (about 3x its size) with a fixed floor. Estimate, not a guarantee."""
    if not last_backup_bytes:
        return minimum
    return max(minimum, 3 * last_backup_bytes)


class InsufficientSpaceError(RuntimeError):
    pass


def ensure_space(path: Path, needed: int, *, critical_free_bytes: int) -> DiskStatus:
    """Refuse to start an operation that would push the disk below the critical floor."""
    usage = shutil.disk_usage(path)
    if usage.free - needed < critical_free_bytes:
        raise InsufficientSpaceError(
            f"{path}: {usage.free / 2**30:.2f} GiB free, operation needs ~{needed / 2**30:.2f} GiB "
            f"and {critical_free_bytes / 2**30:.2f} GiB must stay free"
        )
    level = DiskLevel.OK
    return DiskStatus(str(path), usage.total, usage.free, level)
