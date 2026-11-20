"""Remove everything one data source imported, without touching any other source.

Rollback for a source import (e.g. the first real-data import). ``plan_purge`` is a
read-only dry run; ``execute_purge`` needs the source id twice, a reason and a verified
backup id, and then:

* deletes that source's rows from bronze and silver (``source_id`` AND ``organization_id``);
* deletes its raw upload files from the object store (``import_jobs`` rows stay, with
  ``file_deleted_at`` set, so the audit trail of what was imported remains);
* forgets its sync cursors, so a later run re-snapshots;
* rebuilds gold for the organization from the remaining silver as a new version awaiting
  review, and marks previously approved/pending gold versions ``stale`` (their cells were
  derived from the purged data and are not kept);
* writes one audit entry with counts only.

It refuses when a gold version of the organization is pinned by a research analysis or
export: those cells cannot be dropped silently.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update

from eduintel.modules.audit.service import AuditContext, record
from eduintel.modules.data_sources.models import DataSource
from eduintel.modules.datasets.models import Dataset, DatasetVersion, Layer, PrivacyStatus
from eduintel.modules.datasets.service import new_version
from eduintel.modules.ingestion.models import ImportJob
from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.research.service import pinned_gold_versions
from eduintel.modules.sync.engine import SyncError
from eduintel.modules.sync.models import SyncState
from eduintel.modules.warehouse import gold

WAREHOUSE_TABLES = (
    "ei_bronze.assessment_attempts",
    "ei_bronze.question_responses",
    "ei_silver.assessment_attempts",
    "ei_silver.question_responses",
)
SILVER_DATASETS = ("assessment_attempts", "question_responses")

# Returns None when the backup id names a verified backup, else the reason it does not.
BackupCheck = Callable[[str], str | None]


async def _rows(deps: PipelineDeps, org: uuid.UUID, source_id: uuid.UUID) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in WAREHOUSE_TABLES:
        result = await deps.clickhouse.query(
            f"SELECT count() FROM {table} "  # noqa: S608 fixed identifiers
            "WHERE organization_id = {org:UUID} AND source_id = {src:UUID}",
            parameters={"org": org, "src": source_id},
        )
        counts[table] = int(result.result_rows[0][0])
    return counts


async def plan_purge(deps: PipelineDeps, source_id: uuid.UUID) -> dict[str, Any]:
    """Dry run: what ``execute_purge`` would remove. Reads only."""
    async with deps.sessionmaker() as session:
        source = await session.get(DataSource, source_id)
        if source is None:
            raise SyncError("data source not found")
        jobs = (
            await session.scalars(select(ImportJob).where(ImportJob.source_id == source_id))
        ).all()
        states = (
            await session.scalars(select(SyncState).where(SyncState.source_id == source_id))
        ).all()
        gold_dataset = await session.scalar(
            select(Dataset).where(
                Dataset.organization_id == source.organization_id,
                Dataset.name == gold.GOLD_DATASET,
                Dataset.is_synthetic == source.is_synthetic,
            )
        )
        pinned = (
            sorted(await pinned_gold_versions(session, gold_dataset.id)) if gold_dataset else []
        )
        org, synthetic, name = source.organization_id, source.is_synthetic, source.name
    return {
        "source": {"id": str(source_id), "name": name, "is_synthetic": synthetic},
        "organization_id": str(org),
        "warehouse_rows": await _rows(deps, org, source_id),
        "import_jobs": len(jobs),
        "raw_files": sum(1 for j in jobs if j.file_deleted_at is None),
        "sync_states": len(states),
        "gold": {"rebuilt_for": "organization", "pinned_versions": pinned},
        "blocked": ["gold versions pinned by research"] if pinned else [],
    }


async def execute_purge(
    deps: PipelineDeps,
    source_id: uuid.UUID,
    *,
    confirm_source: uuid.UUID,
    backup_id: str,
    reason: str,
    actor: AuditContext,
    backup_check: BackupCheck,
) -> dict[str, Any]:
    if confirm_source != source_id:
        raise SyncError("--confirm-source must repeat the source id exactly")
    if len(reason.strip()) < 10:
        raise SyncError("a reason of at least 10 characters is required (audited)")
    problem = backup_check(backup_id)
    if problem:
        raise SyncError(f"backup {backup_id!r} is not usable: {problem}")
    plan = await plan_purge(deps, source_id)
    if plan["blocked"]:
        raise SyncError("refusing: " + "; ".join(plan["blocked"]))
    org = uuid.UUID(plan["organization_id"])
    synthetic = bool(plan["source"]["is_synthetic"])

    for table in WAREHOUSE_TABLES:
        await deps.clickhouse.command(
            f"ALTER TABLE {table} DELETE "
            "WHERE organization_id = {org:UUID} AND source_id = {src:UUID}",
            parameters={"org": org, "src": source_id},
            settings={"mutations_sync": 2},
        )
    remaining = await _rows(deps, org, source_id)
    if any(remaining.values()):
        raise SyncError(f"warehouse rows remain after delete: {remaining}")

    now = datetime.now(UTC)
    async with deps.sessionmaker() as session:
        jobs = (
            await session.scalars(select(ImportJob).where(ImportJob.source_id == source_id))
        ).all()
        files = 0
        for job in jobs:
            if job.file_deleted_at is None:
                await deps.store.delete(job.file_key)
                job.file_deleted_at = now
                files += 1
        states = (
            await session.scalars(select(SyncState).where(SyncState.source_id == source_id))
        ).all()
        for state in states:
            await session.delete(state)

        lineage = {"purged_source_id": str(source_id), "reason": "source purge"}
        for name in SILVER_DATASETS:
            rows = await gold.silver_row_count(
                deps.clickhouse, table=name, organization_id=org, is_synthetic=synthetic
            )
            await new_version(
                session,
                organization_id=org,
                name=name,
                layer=Layer.SILVER,
                is_synthetic=synthetic,
                row_count=rows,
                quality_score=100.0,
                retention_policy="silver_24m",
                lineage=lineage,
            )
        gold_dataset = await session.scalar(
            select(Dataset).where(
                Dataset.organization_id == org,
                Dataset.name == gold.GOLD_DATASET,
                Dataset.is_synthetic == synthetic,
            )
        )
        stale = 0
        if gold_dataset is not None:
            stale = len(
                (
                    await session.execute(
                        update(DatasetVersion)
                        .where(
                            DatasetVersion.dataset_id == gold_dataset.id,
                            DatasetVersion.privacy_status.in_(
                                (PrivacyStatus.APPROVED.value, PrivacyStatus.PENDING_REVIEW.value)
                            ),
                        )
                        .values(privacy_status=PrivacyStatus.STALE.value)
                        .returning(DatasetVersion.id)
                    )
                ).all()
            )
        gold_version = await new_version(
            session,
            organization_id=org,
            name=gold.GOLD_DATASET,
            layer=Layer.GOLD,
            is_synthetic=synthetic,
            row_count=0,
            quality_score=100.0,
            retention_policy="gold_indefinite",
            lineage=lineage,
        )
        builds = await gold.build(
            deps.clickhouse,
            organization_id=org,
            is_synthetic=synthetic,
            version=gold_version.version,
            k=deps.settings.gold_min_cell_size,
            keep_versions=set(),  # nothing derived from the purged data survives
        )
        gold_version.row_count = sum(b.rows for b in builds)
        result = {
            "warehouse_rows_deleted": plan["warehouse_rows"],
            "raw_files_deleted": files,
            "sync_states_deleted": len(states),
            "import_jobs_kept": len(jobs),
            "gold_versions_marked_stale": stale,
            "new_gold_version": gold_version.version,
            "backup_id": backup_id,
        }
        record(
            session,
            actor,
            action="sync.purge",
            organization_id=org,
            resource_type="data_source",
            resource_id=source_id,
            metadata={**result, "reason": reason.strip()[:300]},
        )
        await session.commit()
    return result
