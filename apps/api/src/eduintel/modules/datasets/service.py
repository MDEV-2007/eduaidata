"""Dataset metadata, versioning and gold promotion review."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from eduintel.modules.audit.service import AuditContext, record
from eduintel.modules.datasets.models import Dataset, DatasetVersion, Layer, PrivacyStatus
from eduintel.modules.identity.principal import Principal
from eduintel.modules.identity.rbac import Permission

SCHEMA_VERSION = "1.0.0"  # ClickHouse migration 0002


async def new_version(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    name: str,
    layer: Layer,
    is_synthetic: bool,
    row_count: int,
    quality_score: float,
    retention_policy: str,
    lineage: dict[str, Any],
) -> DatasetVersion:
    """Append a version and make it current. Caller owns the transaction."""
    await session.execute(
        insert(Dataset)
        .values(
            id=uuid.uuid4(),
            organization_id=organization_id,
            name=name,
            layer=layer.value,
            is_synthetic=is_synthetic,
            schema_version=SCHEMA_VERSION,
        )
        .on_conflict_do_nothing(index_elements=["organization_id", "name", "layer", "is_synthetic"])
    )
    dataset = await session.scalar(
        select(Dataset)
        .where(
            Dataset.organization_id == organization_id,
            Dataset.name == name,
            Dataset.layer == layer.value,
            Dataset.is_synthetic == is_synthetic,
        )
        .with_for_update()
    )
    if dataset is None:
        raise RuntimeError("dataset row missing after upsert")
    previous = await session.scalar(
        select(DatasetVersion).where(
            DatasetVersion.dataset_id == dataset.id, DatasetVersion.is_current.is_(True)
        )
    )
    next_number = (
        await session.scalar(
            select(func.coalesce(func.max(DatasetVersion.version), 0)).where(
                DatasetVersion.dataset_id == dataset.id
            )
        )
        or 0
    ) + 1
    await session.execute(
        update(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset.id, DatasetVersion.is_current.is_(True))
        .values(is_current=False)
    )
    version = DatasetVersion(
        id=uuid.uuid4(),
        dataset_id=dataset.id,
        version=next_number,
        is_current=True,
        row_count=row_count,
        quality_score=Decimal(str(round(quality_score, 2))),
        privacy_status=(
            PrivacyStatus.RESTRICTED if layer is Layer.SILVER else PrivacyStatus.PENDING_REVIEW
        ).value,
        retention_policy=retention_policy,
        lineage={**lineage, "previous_version_id": str(previous.id) if previous else None},
    )
    session.add(version)
    await session.flush()
    return version


async def published_version(
    session: AsyncSession, *, organization_id: uuid.UUID, name: str, is_synthetic: bool
) -> DatasetVersion | None:
    """Newest approved gold version: the one analytics serves."""
    stmt = (
        select(DatasetVersion)
        .join(Dataset, Dataset.id == DatasetVersion.dataset_id)
        .where(
            Dataset.organization_id == organization_id,
            Dataset.name == name,
            Dataset.layer == Layer.GOLD.value,
            Dataset.is_synthetic == is_synthetic,
            DatasetVersion.privacy_status == PrivacyStatus.APPROVED.value,
        )
        .order_by(DatasetVersion.version.desc())
        .limit(1)
    )
    return await session.scalar(stmt)


@dataclass(frozen=True, slots=True)
class DatasetView:
    dataset: Dataset
    current: DatasetVersion | None


def _scope_for(principal: Principal) -> tuple[frozenset[uuid.UUID] | None, bool]:
    """Returns (org filter, may see silver). Silver metadata needs ingestion:run."""
    gold = principal.scope(Permission.GOLD_READ)
    silver = principal.scope(Permission.INGESTION_RUN)
    if gold.is_empty and silver.is_empty:
        raise PermissionDeniedError("Missing permission: gold:read")
    if gold.all_orgs or silver.all_orgs:
        return None, not silver.is_empty
    return gold.org_ids | silver.org_ids, not silver.is_empty


async def list_datasets(
    session: AsyncSession, principal: Principal, *, organization_id: uuid.UUID | None
) -> list[DatasetView]:
    org_filter, see_silver = _scope_for(principal)
    stmt = select(Dataset, DatasetVersion).outerjoin(
        DatasetVersion,
        (DatasetVersion.dataset_id == Dataset.id) & DatasetVersion.is_current.is_(True),
    )
    if org_filter is not None:
        stmt = stmt.where(Dataset.organization_id.in_(org_filter))
    if organization_id is not None:
        stmt = stmt.where(Dataset.organization_id == organization_id)
    if not see_silver:
        stmt = stmt.where(Dataset.layer == Layer.GOLD.value)
    stmt = stmt.order_by(Dataset.organization_id, Dataset.layer.desc(), Dataset.name)
    rows = (await session.execute(stmt)).all()
    return [DatasetView(dataset=d, current=v) for d, v in rows]


async def _visible_dataset(
    session: AsyncSession, principal: Principal, dataset_id: uuid.UUID
) -> Dataset:
    org_filter, see_silver = _scope_for(principal)
    dataset = await session.get(Dataset, dataset_id)
    if (
        dataset is None
        or (org_filter is not None and dataset.organization_id not in org_filter)
        or (dataset.layer == Layer.SILVER.value and not see_silver)
    ):
        raise NotFoundError("Dataset not found")
    return dataset


async def list_versions(
    session: AsyncSession, principal: Principal, dataset_id: uuid.UUID
) -> Sequence[DatasetVersion]:
    dataset = await _visible_dataset(session, principal, dataset_id)
    stmt = (
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset.id)
        .order_by(DatasetVersion.version.desc())
        .limit(100)
    )
    return (await session.scalars(stmt)).all()


async def _responsible_users(session: AsyncSession, version: DatasetVersion) -> set[uuid.UUID]:
    """Who brought this version's data in: uploaders of its import jobs, the requester of the
    sync run that preceded it and whoever last changed the sync schedule."""
    from eduintel.modules.ingestion.models import ImportJob  # noqa: PLC0415
    from eduintel.modules.jobs.models import JobRun, SchedulerState  # noqa: PLC0415

    users: set[uuid.UUID] = set()
    job_ids = [uuid.UUID(j) for j in (version.lineage or {}).get("import_job_ids", [])]
    if job_ids:
        users.update(
            u
            for u in await session.scalars(
                select(ImportJob.created_by).where(ImportJob.id.in_(job_ids))
            )
            if u is not None
        )
    requester = await session.scalar(
        select(JobRun.requested_by)
        .where(
            JobRun.kind == "eduexport_sync",
            JobRun.created_at <= version.created_at,
            JobRun.requested_by.is_not(None),
        )
        .order_by(JobRun.created_at.desc())
        .limit(1)
    )
    if requester is not None:
        users.add(requester)
    users.update(
        u for u in await session.scalars(select(SchedulerState.updated_by)) if u is not None
    )
    return users


async def review_summary(
    session: AsyncSession, principal: Principal, *, version_id: uuid.UUID
) -> dict[str, Any]:
    """What a reviewer sees before approving: counts, quality, contract, suppression and the
    two-person status. Aggregates and identifiers only; never learner-level data."""
    from eduintel.modules.data_sources.models import DataSource  # noqa: PLC0415
    from eduintel.modules.ingestion.models import ImportJob  # noqa: PLC0415
    from eduintel.modules.organizations.models import Organization  # noqa: PLC0415

    version = await session.get(DatasetVersion, version_id)
    if version is None:
        raise NotFoundError("Dataset version not found")
    dataset = await _visible_dataset(session, principal, version.dataset_id)
    org = await session.get(Organization, dataset.organization_id)
    lineage = version.lineage or {}
    job_ids = [uuid.UUID(j) for j in lineage.get("import_job_ids", [])]
    jobs = (
        (await session.scalars(select(ImportJob).where(ImportJob.id.in_(job_ids)))).all()
        if job_ids
        else []
    )
    sources = (
        {
            s.id: s.name
            for s in await session.scalars(
                select(DataSource).where(DataSource.id.in_({j.source_id for j in jobs}))
            )
        }
        if jobs
        else {}
    )
    imports = []
    suppressed: dict[str, int] = {}
    for job in jobs:
        gold_report = (job.report or {}).get("gold") or {}
        if gold_report.get("version") == version.version:
            for table, info in (gold_report.get("tables") or {}).items():
                suppressed[table] = int(info.get("suppressed_cells") or 0)
        imports.append(
            {
                "import_job_id": str(job.id),
                "source": sources.get(job.source_id),
                "dataset": job.dataset,
                "status": job.status,
                "total_rows": job.total_rows,
                "accepted_rows": job.accepted_rows,
                "rejected_rows": job.rejected_rows,
                "finished_at": job.finished_at.isoformat() if job.finished_at else None,
            }
        )
    responsible = await _responsible_users(session, version) if not dataset.is_synthetic else set()
    blocked = principal.user_id in responsible
    return {
        "dataset": {
            "name": dataset.name,
            "layer": dataset.layer,
            "is_synthetic": dataset.is_synthetic,
        },
        "organization": {"id": str(dataset.organization_id), "name": org.name if org else None},
        "version": version.version,
        "status": version.privacy_status,
        "created_at": version.created_at.isoformat(),
        "row_count": version.row_count,
        "quality_score": float(version.quality_score),
        "contract_version": lineage.get("contract_version"),
        "imports": imports,
        "accepted_rows": sum(i["accepted_rows"] or 0 for i in imports),
        "rejected_rows": sum(i["rejected_rows"] or 0 for i in imports),
        "suppressed_cells": suppressed,
        "review": {
            "two_person_required": not dataset.is_synthetic,
            "responsible_user_ids": sorted(str(u) for u in responsible),
            "you_can_review": principal.has(Permission.DATASET_PROMOTE, dataset.organization_id)
            and not blocked,
            "reason": "Two-person rule: you imported or synced this data" if blocked else None,
            "reviewed_by": str(version.reviewed_by) if version.reviewed_by else None,
            "reviewed_at": version.reviewed_at.isoformat() if version.reviewed_at else None,
        },
    }


async def review_version(
    session: AsyncSession,
    ctx: AuditContext,
    principal: Principal,
    *,
    version_id: uuid.UUID,
    approve: bool,
) -> DatasetVersion:
    version = await session.get(DatasetVersion, version_id, with_for_update=True)
    if version is None:
        raise NotFoundError("Dataset version not found")
    dataset = await _visible_dataset(session, principal, version.dataset_id)
    if not principal.has(Permission.DATASET_PROMOTE, dataset.organization_id):
        raise PermissionDeniedError("Missing permission: dataset:promote")
    # Gold: publication review. Silver: approval for ML training (silver:read:approved);
    # silver is never published either way.
    reviewable = (
        PrivacyStatus.PENDING_REVIEW
        if dataset.layer == Layer.GOLD.value
        else PrivacyStatus.RESTRICTED
    )
    if version.privacy_status != reviewable.value:
        raise ConflictError(f"Version is {version.privacy_status}")
    if not version.is_current:
        # Only the newest build's cells are retained in gold (plus the published one).
        raise ConflictError("A newer build superseded this version; review the current one")
    responsible: set[uuid.UUID] = set()
    if not dataset.is_synthetic:
        # Real data: four-eyes, like real-source contracts (docs/DATA_GOVERNANCE.md 7, 9).
        # Whoever imported the data or triggered/scheduled its sync cannot also approve it.
        responsible = await _responsible_users(session, version)
        if principal.user_id in responsible:
            raise PermissionDeniedError(
                "Two-person rule: the user who imported or synced this data cannot review it"
            )
    version.privacy_status = (PrivacyStatus.APPROVED if approve else PrivacyStatus.REJECTED).value
    version.reviewed_by = principal.user_id
    version.reviewed_at = datetime.now(UTC)
    record(
        session,
        ctx,
        action="dataset.version_approved" if approve else "dataset.version_rejected",
        organization_id=dataset.organization_id,
        resource_type="dataset_version",
        resource_id=version.id,
        metadata={
            "dataset": dataset.name,
            "layer": dataset.layer,
            "version": version.version,
            "is_synthetic": dataset.is_synthetic,
            "imported_by": sorted(str(u) for u in responsible),
            "reviewed_at": version.reviewed_at.isoformat(),
        },
    )
    await session.commit()
    return version


async def approved_training_version(
    session: AsyncSession, *, organization_id: uuid.UUID, name: str, is_synthetic: bool
) -> DatasetVersion | None:
    """The current silver version, if it has been approved for ML training."""
    stmt = (
        select(DatasetVersion)
        .join(Dataset, Dataset.id == DatasetVersion.dataset_id)
        .where(
            Dataset.organization_id == organization_id,
            Dataset.name == name,
            Dataset.layer == Layer.SILVER.value,
            Dataset.is_synthetic == is_synthetic,
            DatasetVersion.is_current.is_(True),
            DatasetVersion.privacy_status == PrivacyStatus.APPROVED.value,
        )
    )
    return await session.scalar(stmt)
