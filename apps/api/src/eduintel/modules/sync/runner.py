"""Wiring for the configured eduexport source (worker cron and CLI)."""

from __future__ import annotations

import uuid
from dataclasses import asdict
from typing import Any

from eduintel.core.config import Settings
from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.sync.client import EduExportClient
from eduintel.modules.sync.engine import Progress, SyncError, sync_source


def client_from(settings: Settings) -> EduExportClient:
    if not settings.eduexport_enabled or settings.eduexport_secret is None:
        raise SyncError("eduexport is not configured (EI_EDUEXPORT_*)")
    return EduExportClient(
        settings.eduexport_url or "",
        settings.eduexport_key_id or "",
        settings.eduexport_secret.get_secret_value(),
    )


async def run_configured(
    deps: PipelineDeps,
    progress: Progress | None = None,
    *,
    max_batches: int | None = None,
    batch_records: int | None = None,
) -> list[dict[str, Any]]:
    """Pull the configured source. ``max_batches``/``batch_records`` bound a run (e.g. a
    first controlled pilot): it stops after that many committed batches per dataset and
    the next run continues from the saved cursor. Same gate as an unbounded run."""
    settings = deps.settings
    if max_batches is not None and max_batches < 1:
        raise SyncError("max_batches must be at least 1")
    if batch_records is not None and batch_records < 100:
        raise SyncError("batch_records must be at least 100")
    client = client_from(settings)
    try:
        results = await sync_source(
            deps,
            client,
            uuid.UUID(settings.eduexport_source_id or ""),
            page_size=min(
                settings.eduexport_page_size, batch_records or settings.eduexport_page_size
            ),
            batch_records=batch_records or settings.eduexport_batch_records,
            max_batches=max_batches,
            progress=progress,
        )
    finally:
        await client.aclose()
    return [asdict(r) for r in results]
