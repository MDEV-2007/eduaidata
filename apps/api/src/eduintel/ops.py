"""Operational gauges refreshed from PostgreSQL on a timer (scraped via /metrics)."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from eduintel.core.observability import DATA_FRESHNESS, GOLD_PENDING, IMPORT_JOBS
from eduintel.modules.datasets.models import Dataset, DatasetVersion, Layer, PrivacyStatus
from eduintel.modules.ingestion.models import ImportJob, JobStatus

logger = logging.getLogger(__name__)
REFRESH_SECONDS = 60


async def refresh_gauges(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    now = datetime.now(UTC)
    async with sessionmaker() as session:
        rows = await session.execute(
            select(ImportJob.status, func.count())
            .where(ImportJob.created_at >= now - timedelta(hours=24))
            .group_by(ImportJob.status)
        )
        counts = dict(rows.all())
        for status in JobStatus:
            IMPORT_JOBS.labels(status=status.value).set(counts.get(status.value, 0))

        fresh = await session.execute(
            select(
                ImportJob.organization_id, ImportJob.is_synthetic, func.max(ImportJob.finished_at)
            )
            .where(
                ImportJob.status.in_(
                    [JobStatus.COMPLETED.value, JobStatus.PARTIALLY_COMPLETED.value]
                )
            )
            .group_by(ImportJob.organization_id, ImportJob.is_synthetic)
        )
        for org_id, synthetic, last in fresh.all():
            if last is not None:
                DATA_FRESHNESS.labels(
                    organization_id=str(org_id), synthetic=str(synthetic).lower()
                ).set((now - last).total_seconds())

        pending = await session.scalar(
            select(func.count())
            .select_from(DatasetVersion)
            .join(Dataset, Dataset.id == DatasetVersion.dataset_id)
            .where(
                Dataset.layer == Layer.GOLD.value,
                DatasetVersion.is_current.is_(True),
                DatasetVersion.privacy_status == PrivacyStatus.PENDING_REVIEW.value,
            )
        )
        GOLD_PENDING.set(pending or 0)


async def gauge_loop(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    while True:
        try:
            await refresh_gauges(sessionmaker)
        except Exception:
            logger.warning("metrics refresh failed", exc_info=True)
        await asyncio.sleep(REFRESH_SECONDS)
